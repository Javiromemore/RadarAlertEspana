#!/usr/bin/env python3
"""Apply the verified dual-feed catalogue changes to the extracted Android source."""
from pathlib import Path
import sys

root = Path(sys.argv[1])

def replace_once(path, old, new):
    file = root / path
    text = file.read_text(encoding="utf-8")
    count = text.count(old)
    if count != 1:
        raise SystemExit(f"Patch abortado: {path}: se esperaba 1 coincidencia y hay {count}")
    file.write_text(text.replace(old, new), encoding="utf-8")

imp = "app/src/main/java/com/radaralert/espana/DatexRadarImporter.kt"
replace_once(
    imp,
    'fun import(input: InputStream): List<RadarPoint> {',
    'fun import(input: InputStream, pointKind: String = "fixed", linearKind: String = "section"): List<RadarPoint> {'
)
old_block = """if (geometryType == "linear" && validPairs.size >= 2 && baseId.isNotBlank()) {
                            // A speed-control section is one line, not two independent point radars.
                            // Store both endpoints; the proximity engine measures distance to the segment.
                            val (lat1, lon1) = validPairs[0]
                            val (lat2, lon2) = validPairs[1]
                            val id = baseId
                            found.putIfAbsent(id, RadarPoint(
                                id, lat1, lon1, "section", "Radar de tramo DGT", "DGT",
                                endLatitude = lat2, endLongitude = lon2
                            ))
                        } else {
                            validPairs.forEachIndexed { index, pair ->
                                val (lat, lon) = pair
                                val id = if (baseId.isBlank()) "dgt-${String.format(Locale.US, "%.6f", lat)}-${String.format(Locale.US, "%.6f", lon)}" else baseId
                                found.putIfAbsent(id, RadarPoint(id, lat, lon, "fixed", "Radar fijo DGT", "DGT"))
                            }
                        }"""
new_block = """if (geometryType == "linear") {
                            // Linear locations are kept as one segment. INVIVE uses the same
                            // geometry but is a possible mobile-surveillance zone, not a fixed section radar.
                            if (validPairs.size >= 2 && validPairs[0] != validPairs[1] && baseId.isNotBlank()) {
                                val (lat1, lon1) = validPairs[0]
                                val (lat2, lon2) = validPairs[1]
                                val isMobile = linearKind == "mobile_possible"
                                found.putIfAbsent(baseId, RadarPoint(
                                    baseId, lat1, lon1, linearKind,
                                    if (isMobile) "Zona INVIVE de vigilancia móvil" else "Radar de tramo DGT",
                                    if (isMobile) "DGT INVIVE" else "DGT",
                                    endLatitude = lat2, endLongitude = lon2
                                ))
                            }
                        } else {
                            validPairs.forEach { pair ->
                                val (lat, lon) = pair
                                val id = if (baseId.isBlank()) "dgt-${String.format(Locale.US, "%.6f", lat)}-${String.format(Locale.US, "%.6f", lon)}" else baseId
                                val isMobile = pointKind == "mobile_possible"
                                found.putIfAbsent(id, RadarPoint(
                                    id, lat, lon, pointKind,
                                    if (isMobile) "Zona INVIVE de vigilancia móvil" else "Radar fijo DGT",
                                    if (isMobile) "DGT INVIVE" else "DGT"
                                ))
                            }
                        }"""
replace_once(imp, old_block, new_block)
replace_once(
    imp,
    """return found.values.distinctBy {
            String.format(Locale.US, "%.5f:%.5f", it.latitude, it.longitude)
        }""",
    """return found.values.distinctBy { point ->
            val start = String.format(Locale.US, "%.6f:%.6f", point.latitude, point.longitude)
            val endLat = point.endLatitude
            val endLon = point.endLongitude
            if (endLat != null && endLon != null) {
                val end = String.format(Locale.US, "%.6f:%.6f", endLat, endLon)
                "${point.kind}:${listOf(start, end).sorted().joinToString("|")}"
            } else "${point.kind}:$start"
        }"""
)
replace_once(
    imp,
    "fun save(points: List<RadarPoint>): Int {",
    "fun save(points: List<RadarPoint>, replaceExisting: Boolean = false): Int {"
)
replace_once(
    imp,
    "val existing = try { JSONArray(file.readText()) } catch (_: Exception) { JSONArray() }",
    "val existing = if (replaceExisting) JSONArray() else try { JSONArray(file.readText()) } catch (_: Exception) { JSONArray() }"
)

downloader = """package com.radaralert.espana

import android.content.Context
import java.net.HttpURLConnection
import java.net.URL

/** Downloads both official DGT DATEX II inventories: fixed/section radars and INVIVE zones. */
class DgtRadarDownloader(context: Context) {
    private val importer = DatexRadarImporter(context)

    fun downloadAndParse(): List<RadarPoint> {
        val fixed = downloadAndImport(FIXED_URLS, "fixed", "section")
        val invive = downloadAndImport(INVIVE_URLS, "mobile_possible", "mobile_possible")
        val merged = (fixed + invive).distinctBy { geometryKey(it) }
        if (fixed.isEmpty() || invive.isEmpty() || merged.isEmpty()) {
            throw IllegalStateException("La DGT no ha devuelto los dos catálogos completos.")
        }
        return merged
    }

    private fun downloadAndImport(urls: List<String>, pointKind: String, linearKind: String): List<RadarPoint> {
        var lastError: Exception? = null
        for (endpoint in urls) {
            var connection: HttpURLConnection? = null
            try {
                connection = (URL(endpoint).openConnection() as HttpURLConnection).apply {
                    requestMethod = "GET"
                    connectTimeout = 20_000
                    readTimeout = 60_000
                    instanceFollowRedirects = true
                    setRequestProperty("Accept", "application/xml,text/xml;q=0.9,*/*;q=0.5")
                    setRequestProperty("User-Agent", "RadarAlertEspana/1.3.1 (Android)")
                }
                val code = connection.responseCode
                if (code !in 200..299) throw IllegalStateException("Servidor DGT respondió HTTP $code")
                val contentType = connection.contentType.orEmpty().lowercase()
                if (contentType.contains("text/html")) {
                    throw IllegalStateException("La DGT devolvió HTML en lugar del XML DATEX2")
                }
                if (connection.contentLengthLong > MAX_DOWNLOAD_BYTES) {
                    throw IllegalStateException("El fichero DGT supera el tamaño permitido")
                }
                val bytes = connection.inputStream.use { input ->
                    BoundedInputStream(input, MAX_DOWNLOAD_BYTES).readBytes()
                }
                if (bytes.size < 1_000) throw IllegalStateException("El XML DGT está vacío o incompleto")
                val points = bytes.inputStream().use { importer.import(it, pointKind, linearKind) }
                if (points.isEmpty()) throw IllegalStateException("El XML DGT no contiene coordenadas reconocibles")
                return points
            } catch (error: Exception) {
                lastError = error
            } finally {
                connection?.disconnect()
            }
        }
        throw IllegalStateException("No se pudo descargar el catálogo DGT ($pointKind).", lastError)
    }

    private fun geometryKey(point: RadarPoint): String {
        val start = "%.6f:%.6f".format(java.util.Locale.US, point.latitude, point.longitude)
        val endLat = point.endLatitude
        val endLon = point.endLongitude
        if (endLat == null || endLon == null) return "${point.kind}:$start"
        val end = "%.6f:%.6f".format(java.util.Locale.US, endLat, endLon)
        return "${point.kind}:${listOf(start, end).sorted().joinToString("|")}"
    }

    private class BoundedInputStream(input: java.io.InputStream, private val maxBytes: Long) :
        java.io.FilterInputStream(input) {
        private var count = 0L
        override fun read(): Int {
            val value = super.read()
            if (value >= 0 && ++count > maxBytes) throw IllegalStateException("Descarga DGT demasiado grande")
            return value
        }
        override fun read(buffer: ByteArray, offset: Int, length: Int): Int {
            val allowed = minOf(length.toLong(), (maxBytes - count + 1).coerceAtLeast(1)).toInt()
            val read = super.read(buffer, offset, allowed)
            if (read > 0) {
                count += read
                if (count > maxBytes) throw IllegalStateException("Descarga DGT demasiado grande")
            }
            return read
        }
    }

    companion object {
        private const val MAX_DOWNLOAD_BYTES = 20L * 1024L * 1024L
        private val FIXED_URLS = listOf(
            "https://nap.dgt.es/datex2/dgt/PredefinedLocationsPublication/radares/content.xml",
            "https://infocar.dgt.es/datex2/dgt/PredefinedLocationsPublication/radares/content.xml"
        )
        private val INVIVE_URLS = listOf(
            "https://nap.dgt.es/datex2/dgt/PredefinedLocationsPublication/tramos_invive/content.xml",
            "https://infocar.dgt.es/datex2/dgt/PredefinedLocationsPublication/tramos_invive/content.xml"
        )
    }
}
"""
(root / "app/src/main/java/com/radaralert/espana/DgtRadarDownloader.kt").write_text(downloader, encoding="utf-8")

replace_once(
    "app/src/main/java/com/radaralert/espana/ProximityEngine.kt",
    'if (distance > rangeMeters || (point.kind != "section" && !isSameDirection(location, point, result[1]))) continue',
    'val isLinear = point.endLatitude != null && point.endLongitude != null\n            if (distance > rangeMeters || (!isLinear && !isSameDirection(location, point, result[1]))) continue'
)
replace_once(
    "app/src/main/java/com/radaralert/espana/RadarRepository.kt",
    'val coordinateKey = String.format(Locale.US, "%.5f:%.5f:%s", point.latitude, point.longitude, point.kind.lowercase())',
    'val startKey = String.format(Locale.US, "%.6f:%.6f", point.latitude, point.longitude)\n            val endKey = if (point.endLatitude != null && point.endLongitude != null) String.format(Locale.US, "%.6f:%.6f", point.endLatitude, point.endLongitude) else null\n            val geometryKey = if (endKey == null) startKey else listOf(startKey, endKey).sorted().joinToString("|")\n            val coordinateKey = "${point.kind.lowercase()}:$geometryKey"'
)
replace_once(
    "app/src/main/java/com/radaralert/espana/MainActivity.kt",
    "val saved = DatexRadarImporter(this).save(points)",
    "val saved = DatexRadarImporter(this).save(points, replaceExisting = true)"
)

replace_once(
    imp,
    """        return points.size
    }

    companion object {
        const val FILE_NAME = "imported_radars.json"
        const val DGT_RADARS_URL = "https://infocar.dgt.es/datex2/dgt/PredefinedLocationsPublication/radares/content.xml"
    }""",
    """        if (replaceExisting) context.getFileStreamPath(OVERRIDE_MARKER).writeText("complete")
        return points.size
    }

    companion object {
        const val FILE_NAME = "imported_radars.json"
        const val OVERRIDE_MARKER = "radar_catalog_override_v131"
        const val DGT_RADARS_URL = "https://nap.dgt.es/datex2/dgt/PredefinedLocationsPublication/radares/content.xml"
    }"""
)
replace_once(
    "app/src/main/java/com/radaralert/espana/RadarRepository.kt",
    """        runCatching {
            context.assets.open("radars.json").bufferedReader().use { it.readText() }
        }.getOrNull()?.let { readDocument(it, byId, byCoordinate) }

        val imported = context.getFileStreamPath(DatexRadarImporter.FILE_NAME)
        if (imported.isFile) {
            runCatching { imported.readText() }.getOrNull()
                ?.let { readDocument(it, byId, byCoordinate) }
        }""",
    """        val imported = context.getFileStreamPath(DatexRadarImporter.FILE_NAME)
        val hasCompleteOverride = context.getFileStreamPath(DatexRadarImporter.OVERRIDE_MARKER).isFile
        if (hasCompleteOverride && imported.isFile) {
            runCatching { imported.readText() }.getOrNull()
                ?.let { readDocument(it, byId, byCoordinate) }
        } else {
            runCatching {
                context.assets.open("radars.json").bufferedReader().use { it.readText() }
            }.getOrNull()?.let { readDocument(it, byId, byCoordinate) }
            if (imported.isFile) {
                runCatching { imported.readText() }.getOrNull()
                    ?.let { readDocument(it, byId, byCoordinate) }
            }
        }"""
)
replace_once(
    "app/src/main/java/com/radaralert/espana/DgtRadarDownloader.kt",
    """        val merged = (fixed + invive).distinctBy { geometryKey(it) }
        if (fixed.isEmpty() || invive.isEmpty() || merged.isEmpty()) {""",
    """        if (fixed.size < 600 || invive.size < 1_000) {
            throw IllegalStateException("Catálogo DGT incompleto: fijos/tramo=${fixed.size}, INVIVE=${invive.size}")
        }
        val merged = (fixed + invive).distinctBy { geometryKey(it) }
        if (merged.isEmpty()) {"""
)

print("PATCH_OK: dual official feeds, segment proximity, geometry deduplication and safe catalogue replacement")
