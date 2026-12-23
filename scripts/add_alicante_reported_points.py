#!/usr/bin/env python3
"""Add Alicante municipal/community control locations without misclassifying them as confirmed fixed cameras.

Coordinates are provisional reported locations gathered from municipal notices and community
mapping sources. They are intentionally tagged control_report so the app does not announce
them as confirmed fixed radars.
"""
import json
import math
import sys
from pathlib import Path

ROOT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("source/RadarAlertEspana")
CATALOG = ROOT / "app/src/main/assets/radars.json"

ALICANTE = [
    ("alicante-puente-rojo-doctor-jimenez-diaz", 38.3501600, -0.5053000, "Bajada del Puente Rojo — Doctor Jiménez Díaz"),
    ("alicante-vila-joiosa-1", 38.3510020, -0.4692890, "Avenida de Villajoyosa"),
    ("alicante-denia-vistahermosa", 38.3734859, -0.4553989, "Avenida de Dénia — Vistahermosa"),
    ("alicante-teulada", 38.3611900, -0.4967800, "Calle Teulada"),
    ("alicante-elche-1", 38.3227061, -0.5125427, "Avenida de Elche"),
    ("alicante-universitat", 38.3736478, -0.5073111, "Avenida de la Universidad"),
    ("alicante-vila-joiosa-2", 38.3495655, -0.4723619, "Avenida de Villajoyosa — segundo punto comunicado"),
    ("alicante-condomina", 38.3634200, -0.4437500, "Avenida de la Condomina"),
    ("alicante-elche-2", 38.3128187, -0.5165220, "Avenida de Elche — segundo punto comunicado"),
]

def meters(a, b):
    lat1, lon1 = a
    lat2, lon2 = b
    mean_lat = math.radians((lat1 + lat2) / 2)
    dx = (lon2 - lon1) * 111320 * math.cos(mean_lat)
    dy = (lat2 - lat1) * 111320
    return math.hypot(dx, dy)

data = json.loads(CATALOG.read_text(encoding="utf-8"))
if not isinstance(data, list):
    raise SystemExit("Catalogue must be a JSON array")

existing_ids = {str(x.get("id", "")) for x in data}
added = 0
for ident, lat, lon, road in ALICANTE:
    if ident in existing_ids:
        continue
    # Keep a separate community report only when the official feed has no point within 35 m.
    if any(meters((lat, lon), (float(x.get("latitude", x.get("lat"))), float(x.get("longitude", x.get("lon"))))) < 35
           for x in data if x.get("latitude", x.get("lat")) is not None and x.get("longitude", x.get("lon")) is not None):
        continue
    data.append({
        "id": ident,
        "latitude": lat,
        "longitude": lon,
        "kind": "control_report",
        "label": "Punto de control comunicado — " + road,
        "source": "Ayuntamiento de Alicante / cartografía comunitaria (ubicación provisional)"
    })
    existing_ids.add(ident)
    added += 1

CATALOG.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
print(f"ALICANTE_REPORTED_POINTS_ADDED={added}")
print(f"CATALOGUE_TOTAL={len(data)}")
