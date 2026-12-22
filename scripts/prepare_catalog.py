#!/usr/bin/env python3
"""Download and validate the official DGT fixed-radar and INVIVE DATEX II feeds."""
import hashlib
import json
import pathlib
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET

TARGET = pathlib.Path(sys.argv[1])
ASSETS = TARGET / "app" / "src" / "main" / "assets"
ASSETS.mkdir(parents=True, exist_ok=True)
RAW_SOURCES = TARGET.parent / "catalog_sources"
RAW_SOURCES.mkdir(parents=True, exist_ok=True)
XSI_TYPE = "{http://www.w3.org/2001/XMLSchema-instance}type"
FEEDS = {
    "fixed": {
        "file": "dgt_fixed.xml",
        "urls": [
            "https://nap.dgt.es/datex2/dgt/PredefinedLocationsPublication/radares/content.xml",
            "https://infocar.dgt.es/datex2/dgt/PredefinedLocationsPublication/radares/content.xml",
        ],
        "sets": {"GUID_Inventario_CinemometrosVelocidadMedia", "GUID_Inventario_CabinasCinemometro"},
    },
    "invive": {
        "file": "dgt_invive.xml",
        "urls": [
            "https://nap.dgt.es/datex2/dgt/PredefinedLocationsPublication/tramos_invive/content.xml",
            "https://infocar.dgt.es/datex2/dgt/PredefinedLocationsPublication/tramos_invive/content.xml",
        ],
        "sets": {"GUID_Inventario_Tramos_Invive"},
    },
}

def local(element):
    return element.tag.split("}")[-1].lower()

def fetch(feed):
    last_error = None
    for url in feed["urls"]:
        for attempt in range(3):
            try:
                request = urllib.request.Request(
                    url,
                    headers={
                        "User-Agent": "Mozilla/5.0 RadarAlertEspana/1.3.1",
                        "Accept": "application/xml,text/xml,*/*",
                    },
                )
                with urllib.request.urlopen(request, timeout=60) as response:
                    data = response.read()
                if len(data) < 1000:
                    raise ValueError(f"respuesta demasiado pequeña: {len(data)} bytes")
                root = ET.fromstring(data)
                set_ids = {
                    e.attrib.get("id", "")
                    for e in root.iter()
                    if local(e) == "predefinedlocationset"
                }
                if not feed["sets"].issubset(set_ids):
                    raise ValueError(f"identidad DATEX no válida; conjuntos encontrados: {sorted(set_ids)}")
                return url, data, root
            except Exception as error:
                last_error = error
                print(f"REINTENTO {url} ({attempt + 1}/3): {error}", flush=True)
                time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"No se pudo descargar {feed['file']} desde los endpoints oficiales: {last_error}")

def parse_feed(name, root):
    records = []
    skipped = {"invalid": 0, "degenerate": 0, "duplicate": 0}
    seen = set()
    publication_time = next(
        (e.text for e in root.iter() if local(e) == "publicationtime" and e.text),
        None,
    )
    for location_set in root.iter():
        if local(location_set) != "predefinedlocationset":
            continue
        set_id = location_set.attrib.get("id", "")
        for outer in list(location_set):
            if local(outer) != "predefinedlocation":
                continue
            geometry = next(
                (e for e in outer.iter() if e is not outer and local(e) == "predefinedlocation"),
                None,
            )
            if geometry is None:
                skipped["invalid"] += 1
                continue
            geometry_type = geometry.attrib.get(XSI_TYPE, "").split(":")[-1].lower()
            coordinates = []
            for point in geometry.iter():
                if local(point) != "pointcoordinates":
                    continue
                values = {
                    local(e): (e.text or "").strip()
                    for e in point.iter()
                    if local(e) in {"latitude", "longitude"}
                }
                try:
                    lat, lon = float(values["latitude"]), float(values["longitude"])
                except (KeyError, ValueError):
                    continue
                if not (27.0 <= lat <= 44.5 and -19.0 <= lon <= 5.5):
                    continue
                coordinates.append((lat, lon))
            radar_id = outer.attrib.get("id", "").strip()
            if not radar_id or not coordinates:
                skipped["invalid"] += 1
                continue

            if name == "fixed":
                if set_id == "GUID_Inventario_CinemometrosVelocidadMedia" and geometry_type == "linear":
                    kind, label, source = "section", "Radar de tramo DGT", "DGT"
                elif set_id == "GUID_Inventario_CabinasCinemometro" and geometry_type == "point":
                    kind, label, source = "fixed", "Radar fijo DGT", "DGT"
                else:
                    skipped["invalid"] += 1
                    continue
            else:
                if set_id != "GUID_Inventario_Tramos_Invive" or geometry_type != "linear":
                    skipped["invalid"] += 1
                    continue
                kind, label, source = "mobile_possible", "Zona INVIVE de vigilancia móvil", "DGT INVIVE"

            item = {
                "id": f"dgt-{name}-{radar_id}",
                "latitude": coordinates[0][0],
                "longitude": coordinates[0][1],
                "kind": kind,
                "label": label,
                "source": source,
            }
            if geometry_type == "linear":
                if len(coordinates) < 2:
                    skipped["invalid"] += 1
                    continue
                end = coordinates[1]
                if coordinates[0] == end:
                    skipped["degenerate"] += 1
                    continue
                item["endLatitude"], item["endLongitude"] = end

            def point_key(pair):
                return (round(pair[0], 6), round(pair[1], 6))
            if "endLatitude" in item:
                geometry_key = (kind, "line", *sorted((point_key(coordinates[0]), point_key((item["endLatitude"], item["endLongitude"])))) )
            else:
                geometry_key = (kind, "point", point_key(coordinates[0]))
            if geometry_key in seen:
                skipped["duplicate"] += 1
                continue
            seen.add(geometry_key)
            records.append(item)

    return records, publication_time, skipped

all_records = []
metadata = {}
for name, feed in FEEDS.items():
    url, data, root = fetch(feed)
    (RAW_SOURCES / feed["file"]).write_bytes(data)
    records, publication_time, skipped = parse_feed(name, root)
    minimum = 600 if name == "fixed" else 1000
    if len(records) < minimum:
        raise RuntimeError(f"Catálogo {name} incompleto: solo {len(records)} registros válidos")
    all_records.extend(records)
    metadata[name] = {
        "url": url,
        "publicationTime": publication_time,
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "imported": len(records),
        "byKind": {
            kind: sum(1 for item in records if item["kind"] == kind)
            for kind in sorted({item["kind"] for item in records})
        },
        "skipped": skipped,
    }
    print(f"{name}: {len(records)} importados; publicación={publication_time}; descartados={skipped}", flush=True)

if len(all_records) < 1600:
    raise RuntimeError(f"Catálogo combinado insuficiente: {len(all_records)}")

json_path = ASSETS / "radars.json"
json_path.write_text(json.dumps(all_records, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
metadata["total"] = len(all_records)
metadata["asset"] = "radars.json"
metadata_path = ASSETS / "catalog_metadata.json"
metadata_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(f"CATÁLOGO LISTO: {len(all_records)} ubicaciones en {json_path}", flush=True)
