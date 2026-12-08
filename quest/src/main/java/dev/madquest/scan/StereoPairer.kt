package dev.madquest.scan

import kotlin.math.abs

internal class StereoPairer<T>(
    private val timestamp: (T) -> Long,
    private val dispose: (T) -> Unit,
) {
    private val pending = List(2) { ArrayDeque<T>() }

    fun offer(eye: Int, frame: T): Pair<T, T>? {
        val own = pending[eye]
        val opposite = pending[1 - eye]
        val stamp = timestamp(frame)
        while (opposite.isNotEmpty() && timestamp(opposite.first()) < stamp - MAX_SKEW_NS) {
            dispose(opposite.removeFirst())
        }
        val matching = opposite.minByOrNull { abs(timestamp(it) - stamp) }
        if (matching != null && abs(timestamp(matching) - stamp) <= MAX_SKEW_NS) {
            while (opposite.isNotEmpty()) {
                val old = opposite.removeFirst()
                if (old === matching) break
                dispose(old)
            }
            while (own.isNotEmpty()) dispose(own.removeFirst())
            return if (eye == 0) frame to matching else matching to frame
        }
        own.addLast(frame)
        while (own.size > 2) dispose(own.removeFirst())
        return null
    }

    fun clear() {
        pending.forEach { frames ->
            while (frames.isNotEmpty()) dispose(frames.removeFirst())
        }
    }

    companion object {
        const val MAX_SKEW_NS = 15_000_000L
    }
}
