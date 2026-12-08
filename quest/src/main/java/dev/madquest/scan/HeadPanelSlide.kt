package dev.madquest.scan

import kotlin.math.abs
import kotlin.math.exp

internal class HeadPanelSlide {
    private var lastTick: Long? = null
    private var angle = 0f

    fun update(now: Long, left: Boolean, right: Boolean): Float {
        val target = when {
            left == right -> 0f
            left -> -MAX_ANGLE
            else -> MAX_ANGLE
        }
        val previous = lastTick
        lastTick = now
        if (previous != null) {
            val seconds = ((now - previous) / 1e9).coerceIn(0.0, .05)
            val blend = (1.0 - exp(-seconds / .075)).toFloat()
            angle += (target - angle) * blend
            if (abs(target - angle) < .15f) angle = target
        }
        return angle
    }

    fun reset() {
        lastTick = null
        angle = 0f
    }

    private companion object {
        const val MAX_ANGLE = 62f
    }
}
