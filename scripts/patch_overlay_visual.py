#!/usr/bin/env python3
"""Replace the basic radar overlay with a readable card for landscape car displays."""
from pathlib import Path
import sys

root = Path(sys.argv[1])
target = root / "app/src/main/java/com/radaralert/espana/RadarOverlayController.kt"
source = r'''package com.radaralert.espana

import android.content.Context
import android.graphics.Color
import android.graphics.PixelFormat
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.view.Gravity
import android.view.WindowManager
import android.widget.LinearLayout
import android.widget.TextView

/** High-contrast floating radar card, visible over Google Maps and other navigation apps. */
class RadarOverlayController(context: Context) {
    private val appContext = context.applicationContext
    private val windows = appContext.getSystemService(Context.WINDOW_SERVICE) as WindowManager
    private val handler = Handler(Looper.getMainLooper())
    private var overlay: LinearLayout? = null
    private var params: WindowManager.LayoutParams? = null
    private val hideTask = Runnable { hideNow() }

    fun show(message: String, preventive: Boolean) {
        handler.post {
            if (Build.VERSION.SDK_INT < Build.VERSION_CODES.M || !Settings.canDrawOverlays(appContext)) return@post

            val accent = if (preventive) 0xFFFFB74D.toInt() else 0xFFFF5252.toInt()
            val background = if (preventive) 0xFF3B2A17.toInt() else 0xFF351719.toInt()
            val card = overlay ?: createCard().also { overlay = it }
            val icon = card.getChildAt(0) as TextView
            val content = card.getChildAt(1) as LinearLayout
            val title = content.getChildAt(0) as TextView
            val detail = content.getChildAt(1) as TextView

            icon.text = if (preventive) "⚠" else "📡"
            icon.setTextColor(accent)
            title.text = if (preventive) "VIGILANCIA PREVENTIVA" else "RADAR DETECTADO"
            title.setTextColor(accent)
            detail.text = message
            card.background = rounded(background, 18f)
            card.elevation = dp(10).toFloat()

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
                val margin = dp(12)
                x = 0
                y = dp(18)
                width = appContext.resources.displayMetrics.widthPixels - margin * 2
            }.also { params = it }

            try {
                if (card.isAttachedToWindow) windows.updateViewLayout(card, layout)
                else windows.addView(card, layout)
                handler.removeCallbacks(hideTask)
                handler.postDelayed(hideTask, 10_000L)
            } catch (_: Exception) {
                hideNow()
            }
        }
    }

    private fun createCard(): LinearLayout {
        val card = LinearLayout(appContext).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(18), dp(14), dp(18), dp(14))
            background = rounded(0xFF351719.toInt(), 18f)
        }
        val icon = TextView(appContext).apply {
            text = "📡"
            textSize = 34f
            gravity = Gravity.CENTER
            setPadding(0, 0, dp(16), 0)
        }
        val content = LinearLayout(appContext).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER_VERTICAL
        }
        val title = TextView(appContext).apply {
            text = "RADAR DETECTADO"
            textSize = 17f
            setTypeface(typeface, Typeface.BOLD)
            maxLines = 1
        }
        val detail = TextView(appContext).apply {
            text = ""
            textSize = 22f
            setTextColor(Color.WHITE)
            setTypeface(typeface, Typeface.BOLD)
            maxLines = 2
            setPadding(0, dp(4), 0, 0)
        }
        content.addView(title)
        content.addView(detail)
        card.addView(icon, LinearLayout.LayoutParams(dp(54), LinearLayout.LayoutParams.WRAP_CONTENT))
        card.addView(content, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        return card
    }

    private fun rounded(color: Int, radiusDp: Float) = GradientDrawable().apply {
        setColor(color)
        cornerRadius = dp(radiusDp.toInt()).toFloat()
        setStroke(dp(2), 0x66FFFFFF)
    }

    private fun dp(value: Int): Int =
        (value * appContext.resources.displayMetrics.density + 0.5f).toInt()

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
'''
target.write_text(source, encoding="utf-8")
print("OVERLAY_CARD_OK")
