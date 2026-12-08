package dev.madquest.scan

import java.nio.ByteBuffer
import kotlin.math.sqrt

internal data class FrameQuality(val brightness: Double, val clipping: Double, val sharpness: Double,
    val detail: Double) {
    val lowDetail get() = sharpness < .27 && detail < 10
    val problem get() = problem(upward = false, steady = false)

    fun problem(upward: Boolean, steady: Boolean): String? =
        when {
            brightness < 37 || (brightness < 58 && clipping > .55) -> "Слишком темно. Добавь света."
            (brightness > 225 && clipping > .55) || (brightness > 208 && clipping > .78) ->
                "Кадр пересвечен. Отведи взгляд от светильника."
            lowDetail && upward && steady -> null
            lowDetail && upward -> "Удерживай взгляд на потолке или захвати стык со стеной."
            lowDetail -> "В кадре мало деталей. Захвати край или контрастный участок."
            sharpness < .27 -> "Кадр смазан. Поворачивайся медленнее."
            else -> null
        }

    companion object {
        fun measure(y: ByteBuffer, stride: Int, step: Int, width: Int, height: Int): FrameQuality {
            val base = y.position()
            fun pixel(x: Int, row: Int) = y.get(base + row * stride + x * step).toInt() and 255
            var sum = 0L
            var clipped = 0
            var count = 0
            var detail = 0.0
            val tiles = mutableListOf<Double>()
            for (row in 0 until 4) for (column in 0 until 4) {
                var gradient = 0L
                var laplacian = 0L
                var tileCount = 0
                for (py in (row * height / 4 + 2) until ((row + 1) * height / 4 - 2) step 7) {
                    for (px in (column * width / 4 + 2) until ((column + 1) * width / 4 - 2) step 7) {
                        val center = pixel(px, py)
                        val left = pixel(px - 2, py)
                        val right = pixel(px + 2, py)
                        val up = pixel(px, py - 2)
                        val down = pixel(px, py + 2)
                        val lx = left + right - 2 * center
                        val ly = up + down - 2 * center
                        gradient += (right - left) * (right - left) + (down - up) * (down - up)
                        laplacian += lx * lx + ly * ly
                        sum += center
                        if (center <= 20 || center >= 234) clipped++
                        tileCount++
                    }
                }
                count += tileCount
                if (tileCount > 0) {
                    val contrast = sqrt(gradient.toDouble() / tileCount)
                    detail = maxOf(contrast, detail)
                    val edgeSharpness = sqrt(laplacian.toDouble() / (gradient + 1))
                    tiles += edgeSharpness * ((contrast - 4.0) / 14.0).coerceIn(0.0, 1.0)
                }
            }
            if (count == 0) return FrameQuality(0.0, 1.0, 0.0, 0.0)
            // Textured tiles carry the focus estimate when much of the view is a plain wall.
            return FrameQuality(sum.toDouble() / count, clipped.toDouble() / count,
                tiles.sortedDescending().take(4).average(), detail)
        }
    }
}
