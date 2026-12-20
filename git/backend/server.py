import asyncio
import json
import math
import os
import logging
import random
import re
import uuid
from contextlib import suppress
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Literal, Optional

from dotenv import load_dotenv
from fastapi import FastAPI, APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse
from motor.motor_asyncio import AsyncIOMotorClient
from pydantic import BaseModel, Field
from pymongo import ASCENDING, DESCENDING, IndexModel
from starlette.middleware.cors import CORSMiddleware
from emergentintegrations.llm.chat import LlmChat, UserMessage, TextDelta, StreamDone

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')

client = AsyncIOMotorClient(os.environ['MONGO_URL'])
db = client[os.environ['DB_NAME']]
logger = logging.getLogger(__name__)

INDEXES: dict[str, list[IndexModel]] = {
    "reservations": [
        IndexModel([("id", ASCENDING)], name="id", unique=True),
        IndexModel([("device_id", ASCENDING), ("created_at", DESCENDING)], name="device_created"),
        IndexModel([("parking_id", ASCENDING), ("status", ASCENDING)], name="parking_status"),
    ],
    "chat_messages": [IndexModel([("session_id", ASCENDING), ("created_at", ASCENDING)], name="session_created")],
    "partner_requests": [IndexModel([("created_at", DESCENDING)], name="created_desc")],
}


async def ensure_indexes() -> None:
    for collection, models in INDEXES.items():
        for model in models:
            try:
                await db[collection].create_indexes([model])
            except Exception as exc:
                logger.error("ensure_indexes(%s.%s): %s", collection, model.document["name"], exc)


app = FastAPI()
api = APIRouter(prefix="/api")

PARKINGS = [
    {"id": "pk-marche", "name": "Parking Grand Marché", "quartier": "Commerce", "address": "Av. du Grand Marché, Bouaké",
     "total": 120, "rate": 300, "lat": 7.6905, "lng": -5.0310, "open": "06h00 – 22h00", "kind": "Surface", "features": ["Gardiennage", "Borne de paiement"]},
    {"id": "pk-cathedrale", "name": "Parking Cathédrale Sainte-Thérèse", "quartier": "Air France", "address": "Bd de la Cathédrale, Bouaké",
     "total": 80, "rate": 250, "lat": 7.6958, "lng": -5.0262, "open": "07h00 – 21h00", "kind": "Surface", "features": ["Ombragé", "Vidéosurveillance"]},
    {"id": "pk-gare", "name": "Parking Gare Routière", "quartier": "Dar-es-Salam", "address": "Gare routière principale, Bouaké",
     "total": 150, "rate": 200, "lat": 7.6842, "lng": -5.0385, "open": "24h/24", "kind": "Surface", "features": ["24h/24", "Gardiennage"]},
    {"id": "pk-mairie", "name": "Parking Hôtel de Ville", "quartier": "Centre administratif", "address": "Place de la Mairie, Bouaké",
     "total": 60, "rate": 300, "lat": 7.6921, "lng": -5.0345, "open": "07h00 – 19h00", "kind": "Surface", "features": ["Borne de paiement", "PMR"]},
    {"id": "pk-chu", "name": "Parking CHU de Bouaké", "quartier": "Kennedy", "address": "Entrée principale CHU, Bouaké",
     "total": 90, "rate": 200, "lat": 7.7012, "lng": -5.0221, "open": "24h/24", "kind": "Surface", "features": ["24h/24", "PMR"]},
    {"id": "pk-universite", "name": "Parking Université Alassane Ouattara", "quartier": "Campus", "address": "Campus 1, Bouaké",
     "total": 110, "rate": 150, "lat": 7.7118, "lng": -5.0402, "open": "06h30 – 20h00", "kind": "Surface", "features": ["Tarif étudiant"]},
    {"id": "pk-stade", "name": "Parking Stade de la Paix", "quartier": "Belleville", "address": "Stade de la Paix, Bouaké",
     "total": 200, "rate": 250, "lat": 7.6798, "lng": -5.0219, "open": "Événements & 08h00 – 20h00", "kind": "Événementiel", "features": ["Grande capacité"]},
]
PARKING_BY_ID = {p["id"]: p for p in PARKINGS}
PAY_METHODS = {"orange_money": "Orange Money", "mtn_momo": "MTN MoMo", "wave": "Wave"}


def now() -> datetime:
    return datetime.now(timezone.utc)


def simulated_occupancy(p: dict) -> int:
    # Smooth time-based occupancy curve per parking, refreshed every 30 seconds.
    t = now().timestamp() / 30
    seed = sum(ord(c) for c in p["id"])
    ratio = 0.62 + 0.3 * math.sin(t / 9 + seed) + 0.06 * math.sin(t / 2.3 + seed * 3)
    return max(0, min(p["total"], int(p["total"] * ratio)))


async def parking_view(p: dict) -> dict:
    reserved = await db.reservations.count_documents({"parking_id": p["id"], "status": "paid", "end_at": {"$gt": now().isoformat()}})
    available = max(0, p["total"] - simulated_occupancy(p) - reserved)
    return {**p, "available": available, "status": "complet" if available == 0 else ("presque" if available < p["total"] * 0.1 else "libre")}


@api.get("/")
async def root():
    return {"app": "IVOIREPARK", "city": "Bouaké"}


@api.get("/parkings")
async def list_parkings():
    return [await parking_view(p) for p in PARKINGS]


@api.get("/parkings/{parking_id}")
async def get_parking(parking_id: str):
    p = PARKING_BY_ID.get(parking_id)
    if not p:
        raise HTTPException(404, "Parking introuvable")
    return await parking_view(p)


class ReservationIn(BaseModel):
    device_id: str = Field(min_length=8, max_length=64)
    parking_id: str
    plate: str = Field(min_length=4, max_length=16)
    phone: str = Field(min_length=8, max_length=20)
    start_at: datetime
    hours: int = Field(ge=1, le=12)
    payment_method: Literal["orange_money", "mtn_momo", "wave"]


class PayIn(BaseModel):
    device_id: str
    otp: str = Field(min_length=4, max_length=6)


def clean(doc: dict) -> dict:
    doc.pop("_id", None)
    return doc


@api.post("/reservations")
async def create_reservation(body: ReservationIn):
    p = PARKING_BY_ID.get(body.parking_id)
    if not p:
        raise HTTPException(404, "Parking introuvable")
    if not re.fullmatch(r"[0-9+ ]{8,20}", body.phone):
        raise HTTPException(400, "Numéro de téléphone invalide")
    if (await parking_view(p))["available"] == 0:
        raise HTTPException(409, "Ce parking est complet pour le moment")
    start = body.start_at if body.start_at.tzinfo else body.start_at.replace(tzinfo=timezone.utc)
    if start < now() - timedelta(minutes=30):
        raise HTTPException(400, "La date de début est déjà passée")
    doc = {
        "id": str(uuid.uuid4()), "device_id": body.device_id, "parking_id": p["id"], "parking_name": p["name"],
        "parking_address": p["address"], "plate": body.plate.upper().strip(), "phone": body.phone.strip(),
        "start_at": start.isoformat(), "end_at": (start + timedelta(hours=body.hours)).isoformat(), "hours": body.hours,
        "rate": p["rate"], "amount": p["rate"] * body.hours, "currency": "XOF",
        "payment_method": body.payment_method, "payment_label": PAY_METHODS[body.payment_method],
        "status": "pending_payment", "ticket_code": None, "created_at": now().isoformat(),
    }
    await db.reservations.insert_one(doc)
    return clean(doc)


@api.post("/reservations/{rid}/pay")
async def pay_reservation(rid: str, body: PayIn):
    # SIMULATED mobile money: any 4-6 digit code validates the payment.
    if not body.otp.isdigit():
        raise HTTPException(400, "Code de confirmation invalide")
    res = await db.reservations.find_one({"id": rid, "device_id": body.device_id})
    if not res:
        raise HTTPException(404, "Réservation introuvable")
    if res["status"] == "paid":
        return clean(res)
    code = "IVP-" + "".join(random.choices("ABCDEFGHJKLMNPQRSTUVWXYZ23456789", k=6))
    tx = f"SIM-{res['payment_method'].upper()}-{random.randint(100000, 999999)}"
    await db.reservations.update_one({"id": rid}, {"$set": {"status": "paid", "ticket_code": code, "transaction_id": tx, "paid_at": now().isoformat()}})
    return clean(await db.reservations.find_one({"id": rid}))


@api.post("/reservations/{rid}/cancel")
async def cancel_reservation(rid: str, body: dict):
    r = await db.reservations.update_one({"id": rid, "device_id": body.get("device_id"), "status": {"$in": ["pending_payment", "paid"]}},
                                         {"$set": {"status": "cancelled"}})
    if not r.matched_count:
        raise HTTPException(404, "Réservation introuvable")
    return {"ok": True}


@api.get("/reservations")
async def my_reservations(device_id: str = Query(min_length=8)):
    docs = await db.reservations.find({"device_id": device_id}, {"_id": 0}).sort("created_at", -1).to_list(100)
    return docs


class PartnerIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    organisation: str = Field(min_length=2, max_length=120)
    profile: Literal["gestionnaire", "collectivite", "entreprise", "autre"]
    contact: str = Field(min_length=6, max_length=120)
    message: Optional[str] = Field(None, max_length=1000)


@api.post("/partners")
async def partner_request(body: PartnerIn):
    doc = {"id": str(uuid.uuid4()), **body.model_dump(), "created_at": now().isoformat()}
    await db.partner_requests.insert_one(doc)
    return {"ok": True, "id": doc["id"]}


SYSTEM_PROMPT = (
    "Tu es Kôkô, l'assistant virtuel d'IVOIREPARK, la plateforme de stationnement intelligent lancée à Bouaké (Côte d'Ivoire). "
    "Réponds toujours en français, de façon chaleureuse, claire et brève (3 à 6 phrases maximum). "
    "IVOIREPARK permet de trouver une place en temps réel, réserver en ligne et payer par Orange Money, MTN MoMo ou Wave. "
    "Le paiement par carte bancaire, les espaces Agents, Gestionnaires et Collectivités, l'application des bornes et la carte de parking "
    "sont en cours de développement. Parkings disponibles à Bouaké : "
    + "; ".join(f"{p['name']} ({p['quartier']}, {p['rate']} FCFA/h, {p['open']})" for p in PARKINGS)
    + ". Pour réserver : aller sur la page Parkings, choisir un parking, indiquer la plaque, la durée et payer par Mobile Money ; "
    "le ticket avec QR code apparaît dans « Mes réservations ». Si tu ne sais pas, invite à contacter le support. N'invente pas de prix."
)


class ChatIn(BaseModel):
    session_id: Optional[str] = None
    message: str = Field(min_length=1, max_length=1500)


@api.post("/chat")
async def chat(req: ChatIn):
    session_id = req.session_id or str(uuid.uuid4())
    history = await db.chat_messages.find({"session_id": session_id}, {"_id": 0, "role": 1, "content": 1}).sort("created_at", 1).to_list(40)
    await db.chat_messages.insert_one({"session_id": session_id, "role": "user", "content": req.message, "created_at": now().isoformat()})
    llm = LlmChat(api_key=os.environ["EMERGENT_LLM_KEY"], session_id=session_id, system_message=SYSTEM_PROMPT,
                  initial_messages=[{"role": "system", "content": SYSTEM_PROMPT}, *history]).with_model("openai", "gpt-5.5")

    async def events():
        reply = []
        try:
            async for ev in llm.stream_message(UserMessage(text=req.message)):
                if isinstance(ev, TextDelta):
                    reply.append(ev.content)
                    yield f"data: {json.dumps({'delta': ev.content})}\n\n"
                elif isinstance(ev, StreamDone):
                    break
        except Exception as exc:
            logger.error("chat error: %s", exc)
            yield f"data: {json.dumps({'error': 'Assistant momentanément indisponible, réessayez.'})}\n\n"
        if reply:
            await db.chat_messages.insert_one({"session_id": session_id, "role": "assistant", "content": "".join(reply), "created_at": now().isoformat()})
        yield f"data: {json.dumps({'done': True, 'session_id': session_id})}\n\n"

    return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


app.include_router(api)
app.add_middleware(CORSMiddleware, allow_credentials=True, allow_origins=os.environ.get('CORS_ORIGINS', '*').split(','),
                   allow_methods=["*"], allow_headers=["*"])
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')


@app.on_event("startup")
async def start_index_build():
    app.state.index_task = asyncio.create_task(ensure_indexes())


@app.on_event("shutdown")
async def shutdown_db_client():
    app.state.index_task.cancel()
    with suppress(asyncio.CancelledError):
        await app.state.index_task
    client.close()

