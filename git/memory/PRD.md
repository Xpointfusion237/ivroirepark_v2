# IVOIREPARK – PRD

## Original problem statement
"Create the IVOIREPARK French-language responsive PWA website for finding, reserving and paying for parking, starting in Bouaké, Côte d'Ivoire. Use the selected second homepage mockup as the visual direction and add a 'Voir la vidéo' call-to-action."
Follow-ups: "ajouter voir la video, car ca été oublier sur la maquete. je veux un site web instalable en application mobile (pwa). je veux un produit complet; pour ce qui n'est pas achevé tu mets en cours de developpement." Payment: Mobile Money simulé (Orange Money, MTN, Wave) + carte via Stripe. "Add the ChatGPT AI Models integration to my app." "Déployer automatiquement avec GitHub Actions" (GitHub connected).

## Architecture
- React (CRA) + Tailwind + shadcn, framer-motion, lenis, react-leaflet (OSM tiles), qrcode.react; PWA (manifest.json, sw.js, install prompt)
- FastAPI + MongoDB: parkings (static catalog + simulated live occupancy), reservations (per device_id), simulated Mobile Money payment, partner requests, AI chat SSE (OpenAI gpt-5.5 via Emergent LLM key)
- GitHub Actions: /app/.github/workflows/deploy.yml (backend check, PWA build, optional DEPLOY_HOOK_URL)

## Personas
Conducteurs (live), Agents / Gestionnaires / Collectivités (en cours de développement)

## Implemented (2026-12-17)
- Home matching mockup #2: hero with masked reveal, 5 green features, Trouver une place / Voir la carte / Voir la vidéo (animated video tour modal), marquee, Comment ça marche, live map band, app promo (3D tilt), 4 audience cards
- Pages: Parkings (search, filter, list/map, réservation), Tarifs, Services, Mes réservations (QR ticket, cancel), Partenaires (form), Aide (FAQ), WIP pages (connexion, inscription, espaces)
- Reservation + SIMULATED mobile money payment (any 4-digit code), digital QR ticket
- AI assistant "Kôkô" (ChatGPT gpt-5.5), streaming, French
- PWA installable with brand icons
- Stripe: NOT available (Stripe sandbox refuses Côte d'Ivoire) → card payment shown "en cours de développement"

## Backlog
- P0: real Mobile Money gateway (CinetPay / PayDunya / Wave API), real logo contact details
- P1: user accounts, agents app (QR scan), managers dashboard, real sensor availability
- P2: Abidjan/Yamoussoukro, parking card, push notifications, real promo video
