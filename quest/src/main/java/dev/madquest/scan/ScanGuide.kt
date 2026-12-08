package dev.madquest.scan

import com.meta.spatial.core.Vector3
import kotlin.math.atan2
import kotlin.math.roundToInt

internal data class ScanTarget(val center: Vector3, val radius: Float)

internal class ScanGuide {
    data class Look(val yaw: Double, val pitch: Double)
    data class Hint(val arrow: String, val title: String, val detail: String)

    private val covered = BooleanArray(ROOM_SECTORS)
    private var startYaw: Double? = null
    private var target: ScanTarget? = null
    val count get() = covered.take(size).count { it }
    val size get() = if (target == null) ROOM_SECTORS else DIRECTIONS

    fun reset(scanTarget: ScanTarget? = null) {
        covered.fill(false)
        startYaw = null
        target = scanTarget
    }

    fun record(look: Look, position: Vector3) {
        val index = target?.let {
            val angle = Math.toDegrees(atan2((position.x - it.center.x).toDouble(), (position.z - it.center.z).toDouble()))
            column(angle)
        } ?: run {
            val origin = startYaw ?: look.yaw.also { startYaw = it }
            val band = when {
                look.pitch > 23 -> 1
                look.pitch < -23 -> 2
                else -> 0
            }
            band * DIRECTIONS + column(look.yaw - origin)
        }
        covered[index] = true
    }

    fun hint(): Hint {
        if (target != null) {
            return if (count < 3) Hint("↔", "Сними доступные стороны",
                "Держи предмет целиком в кадре. Плавно меняй угол, насколько позволяет место.")
            else Hint("↕", "Сними детали с разной высоты",
                "Покажи низ, верх и мелкие детали. Готовую часть можно сохранить уже сейчас.")
        }

        val walls = covered.take(DIRECTIONS).count { it }
        return when {
            walls < 4 -> Hint("↔", "Плавно осмотрись",
                "Снимай с того места, где стоишь. Если удобно, немного сместись или наклонись.")
            covered.asList().subList(DIRECTIONS, DIRECTIONS * 2).count { it } < 4 ->
                Hint("↑", "Если виден верх комнаты, сними его", "Посмотри на верх стен и потолок, когда будет удобно.")
            covered.asList().subList(DIRECTIONS * 2, ROOM_SECTORS).count { it } < 4 ->
                Hint("↓", "Если виден пол, сними его", "Посмотри вниз и на нижние части мебели.")
            else -> Hint("✓", "Можно сохранить скан", "Или продолжи съёмку деталей, которые хочешь добавить.")
        }
    }

    private fun column(angle: Double) = Math.floorMod((angle / 45).roundToInt(), DIRECTIONS)

    companion object {
        private const val DIRECTIONS = 8
        const val ROOM_SECTORS = DIRECTIONS * 3
    }
}
