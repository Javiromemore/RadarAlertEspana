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

# One announcement per pass: re-arm only after leaving the 1.8 km reset radius.
# This avoids repeating the same voice warning every two minutes while stopped nearby.
replace_once(
    "app/src/main/java/com/radaralert/espana/ProximityEngine.kt",
    "    private val announced = mutableMapOf<String, Long>()\n    private val rangeMeters = 1_200f\n    private val resetMeters = 1_800f\n    private val cooldownMs = 120_000L",
    "    private val announced = mutableSetOf<String>()\n    private val rangeMeters = 1_200f\n    private val resetMeters = 1_800f"
)
replace_once(
    "app/src/main/java/com/radaralert/espana/ProximityEngine.kt",
    "            val last = announced[point.id]\n            if (last != null && now - last < cooldownMs) continue",
    "            if (point.id in announced) continue"
)
replace_once(
    "app/src/main/java/com/radaralert/espana/ProximityEngine.kt",
    "        closest?.let { announced[it.point.id] = now }",
    "        closest?.let { announced.add(it.point.id) }"
)
replace_once(
    "app/src/main/java/com/radaralert/espana/ProximityEngine.kt",
    '        "section" -> "Radar de tramo próximo"\n        "mobile_possible" -> "Posible zona de vigilancia móvil. Aviso preventivo"\n        "mobile_report" -> "Aviso colaborativo de posible radar móvil"\n        "control_report" -> "Aviso colaborativo de control comunicado"\n        else -> "Radar fijo próximo"',
    '        "section" -> "Control de velocidad media próximo"\n        "mobile_possible" -> "Zona de vigilancia preventiva. No confirma un radar activo"\n        "mobile_report" -> "Aviso colaborativo de posible radar móvil"\n        "control_report" -> "Aviso colaborativo de control comunicado"\n        else -> "Radar fijo próximo"'
)
# Do not compare the vehicle's travel bearing with the bearing TO a roadside radar:
# roadside fixed cameras are normally lateral to the road. Only apply a heading
# filter when the source explicitly supplies a reliable enforcement direction.
replace_once(
    "app/src/main/java/com/radaralert/espana/ProximityEngine.kt",
    '        // The vehicle must be travelling generally towards the point. If the feed\n        // provides an approach direction, also require the vehicle course to agree.\n        if (angularDifference(location.bearing, bearingToPoint) > HEADING_TOLERANCE_DEGREES) return false\n        val expectedDirection = point.directionDegrees ?: return true\n        return angularDifference(location.bearing, expectedDirection) <= HEADING_TOLERANCE_DEGREES',
    '        // Never compare course with the bearing TO the camera: fixed roadside\n        // cameras are usually lateral to the road. Filter only when the feed provides\n        // an explicit enforcement direction; otherwise preserve the alert.\n        val expectedDirection = point.directionDegrees ?: return true\n        return angularDifference(location.bearing, expectedDirection) <= HEADING_TOLERANCE_DEGREES'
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


# Floating alert overlay for navigation apps (requires the user's Android overlay permission).
manifest = root / "app/src/main/AndroidManifest.xml"
manifest_text = manifest.read_text(encoding="utf-8")
permission = '    <uses-permission android:name="android.permission.SYSTEM_ALERT_WINDOW" />'
if permission not in manifest_text:
    needle = '    <uses-permission android:name="android.permission.POST_NOTIFICATIONS" />'
    if manifest_text.count(needle) != 1:
        raise SystemExit("Patch overlay abortado: no se encontró el punto de inserción del permiso")
    manifest.write_text(manifest_text.replace(needle, needle + "\n" + permission), encoding="utf-8")

overlay_source = """package com.radaralert.espana

import android.content.Context
import android.graphics.Color
import android.graphics.PixelFormat
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.view.Gravity
import android.view.WindowManager
import android.widget.TextView

/** Brief, non-interactive alert shown above navigation apps when overlay permission is granted. */
class RadarOverlayController(context: Context) {
    private val appContext = context.applicationContext
    private val windows = appContext.getSystemService(Context.WINDOW_SERVICE) as WindowManager
    private val handler = Handler(Looper.getMainLooper())
    private var overlay: TextView? = null
    private var params: WindowManager.LayoutParams? = null
    private val hideTask = Runnable { hideNow() }

    fun show(message: String, preventive: Boolean) {
        handler.post {
            if (Build.VERSION.SDK_INT < Build.VERSION_CODES.M || !Settings.canDrawOverlays(appContext)) return@post
            val label = if (preventive) "ZONA INVIVE · VIGILANCIA PREVENTIVA" else "RADAR PRÓXIMO"
            val view = overlay ?: TextView(appContext).apply {
                setTextColor(Color.WHITE)
                textSize = 18f
                gravity = Gravity.CENTER
                setPadding(22, 16, 22, 16)
                maxLines = 3
                elevation = 12f
            }.also { overlay = it }
            view.text = "$label\\n$message"
            view.setBackgroundColor(if (preventive) 0xFF8A4B08.toInt() else 0xFF9B1C1C.toInt())
            val layout = params ?: WindowManager.LayoutParams(
                WindowManager.LayoutParams.MATCH_PARENT,
                WindowManager.LayoutParams.WRAP_CONTENT,
                WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
                WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
                    WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL or
                    WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
                PixelFormat.TRANSLUCENT
            ).apply {
                gravity = Gravity.TOP or Gravity.CENTER_HORIZONTAL
                y = (24 * appContext.resources.displayMetrics.density).toInt()
            }.also { params = it }
            try {
                if (view.isAttachedToWindow) windows.updateViewLayout(view, layout)
                else windows.addView(view, layout)
                handler.removeCallbacks(hideTask)
                handler.postDelayed(hideTask, 8_000L)
            } catch (_: Exception) {
                hideNow()
            }
        }
    }

    fun hide() {
        handler.post { hideNow() }
    }

    private fun hideNow() {
        handler.removeCallbacks(hideTask)
        overlay?.let { view ->
            try {
                if (view.isAttachedToWindow) windows.removeView(view)
            } catch (_: Exception) { }
        }
        overlay = null
        params = null
    }
}
"""
(root / "app/src/main/java/com/radaralert/espana/RadarOverlayController.kt").write_text(overlay_source, encoding="utf-8")

service = "app/src/main/java/com/radaralert/espana/AlertLocationService.kt"
replace_once(
    service,
    "    private var radarCount = 0",
    "    private var radarCount = 0\n    private lateinit var overlayController: RadarOverlayController"
)
replace_once(
    service,
    "        radarCount = radarPoints.size",
    "        radarCount = radarPoints.size\n        overlayController = RadarOverlayController(this)"
)
replace_once(
    service,
    "            if (ttsReady) {\n                tts?.speak(spoken, TextToSpeech.QUEUE_FLUSH, null, \"radar-${alert.point.id}\")\n            }",
    "            if (ttsReady) {\n                tts?.speak(spoken, TextToSpeech.QUEUE_FLUSH, null, \"radar-${alert.point.id}\")\n            }\n            if (::overlayController.isInitialized) {\n                overlayController.show(spoken, alert.point.kind == \"mobile_possible\")\n            }"
)
replace_once(
    service,
    "        tts = null\n        getSystemService(NotificationManager::class.java).cancel(NOTIFICATION_ID)",
    "        tts = null\n        if (::overlayController.isInitialized) overlayController.hide()\n        getSystemService(NotificationManager::class.java).cancel(NOTIFICATION_ID)"
)

main = "app/src/main/java/com/radaralert/espana/MainActivity.kt"
replace_once(
    main,
    "import android.os.Bundle",
    "import android.os.Bundle\nimport android.provider.Settings"
)
replace_once(
    main,
    "    private lateinit var toggle: Button",
    "    private lateinit var toggle: Button\n    private lateinit var overlayButton: Button"
)
replace_once(
    main,
    "        root.addView(toggle)\n        val importButton = Button(this).apply {",
    """        root.addView(toggle)
        overlayButton = Button(this).apply {
            text = "ACTIVAR AVISOS FLOTANTES SOBRE MAPS"
            textSize = 16f
            setOnClickListener {
                if (Settings.canDrawOverlays(this@MainActivity)) {
                    Toast.makeText(this@MainActivity, "Avisos flotantes ya permitidos", Toast.LENGTH_SHORT).show()
                } else {
                    try {
                        startActivity(Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:$packageName")))
                    } catch (_: Exception) {
                        Toast.makeText(this@MainActivity, "No se pudo abrir el permiso de ventanas flotantes", Toast.LENGTH_LONG).show()
                    }
                }
            }
        }
        root.addView(overlayButton)
        val importButton = Button(this).apply {"""
)
replace_once(
    main,
    "        if (::toggle.isInitialized) updateToggleState()",
    "        if (::toggle.isInitialized) updateToggleState()\n        if (::overlayButton.isInitialized) overlayButton.text = if (Settings.canDrawOverlays(this)) \"AVISOS FLOTANTES ACTIVOS\" else \"ACTIVAR AVISOS FLOTANTES SOBRE MAPS\""
)

# Background location and boot recovery (Android 10+).
# ACCESS_BACKGROUND_LOCATION is requested through the system app settings on Android 11+;
# starting a location FGS at boot is attempted only when the user explicitly enabled alerts
# and granted background location. Android may still enforce OEM/OS restrictions.
manifest = root / "app/src/main/AndroidManifest.xml"
manifest_text = manifest.read_text(encoding="utf-8")
for permission_name in (
    "android.permission.ACCESS_BACKGROUND_LOCATION",
    "android.permission.RECEIVE_BOOT_COMPLETED",
):
    permission_line = f'    <uses-permission android:name="{permission_name}" />'
    if permission_line not in manifest_text:
        needle = '    <uses-permission android:name="android.permission.ACCESS_COARSE_LOCATION" />'
        if manifest_text.count(needle) != 1:
            raise SystemExit(f"Patch background abortado: no se encontró inserción para {permission_name}")
        manifest_text = manifest_text.replace(needle, needle + "\n" + permission_line)
receiver = '''        <receiver android:name=".BootReceiver" android:enabled="true" android:exported="false">
            <intent-filter>
                <action android:name="android.intent.action.BOOT_COMPLETED" />
            </intent-filter>
        </receiver>
'''
if 'android:name=".BootReceiver"' not in manifest_text:
    needle = '        <service android:name=".AlertLocationService"'
    if manifest_text.count(needle) != 1:
        raise SystemExit("Patch background abortado: no se encontró declaración del servicio")
    manifest_text = manifest_text.replace(needle, receiver + needle)
manifest.write_text(manifest_text, encoding="utf-8")

boot_receiver = '''package com.radaralert.espana

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build

/** Restores alerts after reboot only when the user enabled them and granted background location. */
class BootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent?) {
        if (intent?.action != Intent.ACTION_BOOT_COMPLETED) return
        val prefs = context.getSharedPreferences(AlertLocationService.PREFS_NAME, Context.MODE_PRIVATE)
        if (!prefs.getBoolean(AlertLocationService.PREF_ALERTS_ENABLED, false)) return
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q &&
            context.checkSelfPermission(android.Manifest.permission.ACCESS_BACKGROUND_LOCATION) != PackageManager.PERMISSION_GRANTED) {
            return
        }
        if (context.checkSelfPermission(android.Manifest.permission.ACCESS_FINE_LOCATION) != PackageManager.PERMISSION_GRANTED) return
        try {
            val serviceIntent = Intent(context, AlertLocationService::class.java).setAction(AlertLocationService.ACTION_START)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) context.startForegroundService(serviceIntent)
            else context.startService(serviceIntent)
        } catch (_: Exception) {
            // OEM battery policies or Android background-start restrictions can block boot recovery.
        }
    }
}
'''
(root / "app/src/main/java/com/radaralert/espana/BootReceiver.kt").write_text(boot_receiver, encoding="utf-8")

service = "app/src/main/java/com/radaralert/espana/AlertLocationService.kt"
replace_once(
    service,
    '        const val ACTION_STOP = "com.radaralert.espana.action.STOP_ALERTS"',
    '''        const val ACTION_STOP = "com.radaralert.espana.action.STOP_ALERTS"
        const val ACTION_START = "com.radaralert.espana.action.START_ALERTS"
        const val PREFS_NAME = "radar_alert_preferences"
        const val PREF_ALERTS_ENABLED = "alerts_enabled"'''
)
replace_once(
    service,
    '''        if (intent?.action == ACTION_STOP) {
            stopSelf()
            return START_NOT_STICKY
        }
        // Avoid an automatic background restart after Android kills the process:
        // location foreground services must be started from a valid foreground context.
        return START_NOT_STICKY''',
    '''        val prefs = getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
        if (intent?.action == ACTION_STOP) {
            prefs.edit().putBoolean(PREF_ALERTS_ENABLED, false).apply()
            stopSelf()
            return START_NOT_STICKY
        }
        prefs.edit().putBoolean(PREF_ALERTS_ENABLED, true).apply()
        // The foreground notification is created in onCreate before location updates.
        // Sticky restart is useful after process reclamation; boot recovery is separately
        // gated by explicit user opt-in and ACCESS_BACKGROUND_LOCATION.
        return START_STICKY'''
)
replace_once(
    service,
    '''        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M &&
            checkSelfPermission(android.Manifest.permission.ACCESS_FINE_LOCATION) != android.content.pm.PackageManager.PERMISSION_GRANTED) {
            stopSelf()
            return
        }''',
    '''        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M &&
            checkSelfPermission(android.Manifest.permission.ACCESS_FINE_LOCATION) != android.content.pm.PackageManager.PERMISSION_GRANTED) {
            stopSelf()
            return
        }
        getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE).edit()
            .putBoolean(PREF_ALERTS_ENABLED, true).apply()'''
)

main = "app/src/main/java/com/radaralert/espana/MainActivity.kt"
replace_once(
    main,
    "    private lateinit var overlayButton: Button",
    "    private lateinit var overlayButton: Button\n    private lateinit var backgroundLocationButton: Button"
)
replace_once(
    main,
    '''        root.addView(overlayButton)
        val importButton = Button(this).apply {''',
    '''        root.addView(overlayButton)
        backgroundLocationButton = Button(this).apply {
            text = "CONFIGURAR UBICACIÓN SIEMPRE Y ARRANQUE AUTOMÁTICO"
            textSize = 15f
            setOnClickListener {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q &&
                    checkSelfPermission(Manifest.permission.ACCESS_BACKGROUND_LOCATION) != PackageManager.PERMISSION_GRANTED) {
                    Toast.makeText(this@MainActivity,
                        "En Permisos de la aplicación > Ubicación, selecciona «Permitir siempre» para recuperar alertas tras reiniciar.",
                        Toast.LENGTH_LONG).show()
                }
                try {
                    startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:$packageName")))
                } catch (_: Exception) {
                    Toast.makeText(this@MainActivity, "No se pudieron abrir los ajustes de la aplicación", Toast.LENGTH_LONG).show()
                }
            }
        }
        root.addView(backgroundLocationButton)
        val importButton = Button(this).apply {''')
replace_once(
    main,
    '''        if (::toggle.isInitialized) updateToggleState()
        if (::overlayButton.isInitialized) overlayButton.text = if (Settings.canDrawOverlays(this)) "AVISOS FLOTANTES ACTIVOS" else "ACTIVAR AVISOS FLOTANTES SOBRE MAPS"''',
    '''        if (::toggle.isInitialized) updateToggleState()
        if (::overlayButton.isInitialized) overlayButton.text = if (Settings.canDrawOverlays(this)) "AVISOS FLOTANTES ACTIVOS" else "ACTIVAR AVISOS FLOTANTES SOBRE MAPS"
        if (::backgroundLocationButton.isInitialized) {
            val granted = Build.VERSION.SDK_INT < Build.VERSION_CODES.Q ||
                checkSelfPermission(Manifest.permission.ACCESS_BACKGROUND_LOCATION) == PackageManager.PERMISSION_GRANTED
            backgroundLocationButton.text = if (granted) "UBICACIÓN EN SEGUNDO PLANO PERMITIDA" else "CONFIGURAR UBICACIÓN SIEMPRE Y ARRANQUE AUTOMÁTICO"
        }''')
replace_once(
    main,
    '''        if (active) {
            stopService(Intent(this, AlertLocationService::class.java))''',
    '''        if (active) {
            getSharedPreferences(AlertLocationService.PREFS_NAME, MODE_PRIVATE).edit()
                .putBoolean(AlertLocationService.PREF_ALERTS_ENABLED, false).apply()
            stopService(Intent(this, AlertLocationService::class.java))'''
)
replace_once(
    main,
    '''        if (checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) != PackageManager.PERMISSION_GRANTED) {
            active = false''',
    '''        if (checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) != PackageManager.PERMISSION_GRANTED) {
            active = false'''
)
print("PATCH_OK: background location settings, explicit boot opt-in, boot receiver and sticky foreground GPS service")

print("PATCH_OK: dual official feeds, segment proximity, safe catalogue replacement and navigation overlay")

