#!/usr/bin/env python3
"""Add a true vehicle-relative radar direction arrow to the floating alert card."""
from pathlib import Path
import sys

root = Path(sys.argv[1])

def replace_once(relative_path, old, new):
    path = root / relative_path
    source = path.read_text(encoding="utf-8")
    count = source.count(old)
    if count != 1:
        raise SystemExit(f"Direction patch aborted: {relative_path}: expected 1 match, found {count}")
    path.write_text(source.replace(old, new), encoding="utf-8")

engine = "app/src/main/java/com/radaralert/espana/ProximityEngine.kt"
replace_once(
    engine,
    "    data class Alert(val point: RadarPoint, val distanceMeters: Int, val spokenText: String)",
    "    data class Alert(val point: RadarPoint, val distanceMeters: Int, val spokenText: String, val relativeBearingDegrees: Float?)"
)
replace_once(
    engine,
    "            val alert = Alert(point, distance.toInt(), messageFor(point))",
    """            // Relative bearing is clockwise from the vehicle's forward direction.
            // If GPS course is unavailable (e.g. stationary), leave the arrow neutral.
            val relativeBearing = if (location.hasBearing()) {
                ((result[1] - location.bearing + 540f) % 360f) - 180f
            } else null
            val alert = Alert(point, distance.toInt(), messageFor(point), relativeBearing)"""
)

service = "app/src/main/java/com/radaralert/espana/AlertLocationService.kt"
replace_once(
    service,
    'overlayController.show(spoken, alert.point.kind == "mobile_possible")',
    'overlayController.show(spoken, alert.point.kind == "mobile_possible", alert.relativeBearingDegrees)'
)

overlay = "app/src/main/java/com/radaralert/espana/RadarOverlayController.kt"
replace_once(
    overlay,
    "fun show(message: String, preventive: Boolean) {",
    "fun show(message: String, preventive: Boolean, relativeBearingDegrees: Float?) {"
)
replace_once(
    overlay,
    "            val detail = content.getChildAt(1) as TextView",
    """            val detail = content.getChildAt(1) as TextView
            val direction = card.getChildAt(2) as TextView"""
)
replace_once(
    overlay,
    "            detail.text = message",
    """            detail.text = message
            direction.text = if (relativeBearingDegrees == null) "•" else "↑"
            direction.rotation = relativeBearingDegrees ?: 0f"""
)
replace_once(
    overlay,
    """        card.addView(content, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        return card""",
    """        card.addView(content, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        val direction = TextView(appContext).apply {
            text = "•"
            textSize = 34f
            gravity = Gravity.CENTER
            setTextColor(Color.WHITE)
            setTypeface(typeface, Typeface.BOLD)
            contentDescription = "Dirección del radar respecto al sentido de marcha"
        }
        card.addView(direction, LinearLayout.LayoutParams(dp(42), LinearLayout.LayoutParams.WRAP_CONTENT))
        return card"""
)
print("RELATIVE_DIRECTION_ARROW_OK")
