package dev.madquest.scan

import android.content.Context
import android.content.res.ColorStateList
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.RippleDrawable
import android.view.Gravity
import android.view.View
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.TextView
import kotlin.math.roundToInt
import java.util.Locale

internal class ScanPanel(context: Context, onPlay: () -> Unit, onFinish: () -> Unit, onFolder: () -> Unit,
    onMode: (Boolean) -> Unit, onDistance: (Float) -> Unit, onSize: () -> Unit) :
    LinearLayout(context) {
    data class State(val hint: ScanGuide.Hint, val phase: String, val note: String, val frames: Int?,
        val coverage: Int, val directions: Int, val action: String, val canFinish: Boolean, val canChoose: Boolean,
        val folderAction: String, val saving: Boolean, val warning: Boolean, val objectMode: Boolean,
        val setup: Boolean, val distance: Float, val size: Float)

    private val accent = Color.rgb(112, 220, 184)
    private val secondary = Color.rgb(198, 202, 201)
    private val phase = label(17f, accent)
    private val heading = label(29f, Color.WHITE).apply { typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL) }
    private val detail = label(19f, secondary)
    private val arrow = label(40f, accent).apply { gravity = Gravity.CENTER }
    private val note = label(17f, secondary)
    private val counts = label(15f, secondary)
    private val progress = ProgressBar(context, null, android.R.attr.progressBarStyleHorizontal).apply {
        progressTintList = ColorStateList.valueOf(accent)
    }
    private val room = button(false) { onMode(false) }.apply { text = "Комната" }
    private val item = button(false) { onMode(true) }.apply { text = "Объект" }
    private val farther = button(false) { onDistance(.25f) }.apply { text = "Дальше +" }
    private val closer = button(false) { onDistance(-.25f) }.apply { text = "Ближе −" }
    private val zone = button(false, onSize)
    private val play = button(true, onPlay)
    private val finish = button(true, onFinish).apply { text = "Сохранить сейчас" }
    private val folder = button(false, onFolder)
    private val modes = LinearLayout(context)
    private val targetControls = LinearLayout(context)
    private var previous: State? = null

    init {
        orientation = VERTICAL
        gravity = Gravity.CENTER_VERTICAL
        background = surface(Color.rgb(24, 27, 27), 16)
        setPadding(dp(24), dp(16), dp(24), dp(16))
        addButtons(modes, listOf(room, item), 44)
        addView(phase)
        addView(LinearLayout(context).apply {
            gravity = Gravity.CENTER_VERTICAL
            addView(arrow, LayoutParams(dp(56), dp(64)).apply { marginEnd = dp(12) })
            addView(LinearLayout(context).apply {
                orientation = VERTICAL
                addView(heading)
                addView(detail)
            }, LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f))
        }, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT).apply { topMargin = dp(8) })
        addView(note, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT).apply { topMargin = dp(8) })
        addView(progress, LayoutParams(LayoutParams.MATCH_PARENT, dp(12)).apply { topMargin = dp(8) })
        addView(counts)
        addButtons(targetControls, listOf(closer, farther, zone), 44)
        addButtons(LinearLayout(context), listOf(finish, play, folder), 52)
    }

    fun render(state: State) {
        if (state == previous) return
        previous = state
        phase.text = if (state.setup && state.objectMode)
            "Дальность метки: ${meters(state.distance)} м" else state.phase
        heading.text = state.hint.title
        detail.text = state.hint.detail
        arrow.text = state.hint.arrow
        arrow.visibility = if (state.hint.arrow.isEmpty()) GONE else VISIBLE
        note.text = state.note
        note.visibility = if (state.note.isEmpty()) GONE else VISIBLE
        note.setTextColor(if (state.warning) Color.rgb(255, 195, 106) else secondary)
        progress.max = state.directions
        progress.progress = state.coverage
        progress.visibility = if (state.canFinish) VISIBLE else GONE
        counts.text = state.frames?.let {
            "Пар: $it  ·  Ракурсов: ${state.coverage} из ${state.directions}" +
                if (state.canFinish) "  ·  B / Y — сохранить" else ""
        }
        counts.visibility = if (state.frames == null) GONE else VISIBLE
        play.text = state.action
        styleButton(play, !state.canFinish)
        listOf(play, finish, folder).forEach { it.isEnabled = !state.saving }
        finish.visibility = if (state.canFinish) VISIBLE else GONE
        folder.visibility = if (state.canChoose) VISIBLE else GONE
        folder.text = state.folderAction
        modes.visibility = if (state.setup) VISIBLE else GONE
        targetControls.visibility = if (state.setup && state.objectMode) VISIBLE else GONE
        styleButton(room, !state.objectMode)
        styleButton(item, state.objectMode)
        zone.text = "Зона Ø ${meters(state.size)} м"
    }

    private fun label(size: Float, color: Int) = TextView(context).apply {
        textSize = size
        setTextColor(color)
    }

    private fun button(primary: Boolean, click: () -> Unit) = Button(context).apply {
        isAllCaps = false
        textSize = 17f
        styleButton(this, primary)
        foreground = RippleDrawable(ColorStateList.valueOf(0x25000000), null, surface(Color.WHITE, 8))
        setOnClickListener { click() }
    }

    private fun styleButton(button: Button, primary: Boolean) {
        button.setTextColor(if (primary) Color.rgb(14, 33, 25) else Color.WHITE)
        button.background = surface(if (primary) accent else Color.rgb(52, 57, 55), 8)
    }

    private fun addButtons(row: LinearLayout, buttons: List<Button>, height: Int) {
        buttons.forEach { button ->
            row.addView(button, LayoutParams(0, dp(height), 1f).apply { marginEnd = dp(8) })
        }
        addView(row, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT).apply { topMargin = dp(8) })
    }

    private fun surface(color: Int, radius: Int) = GradientDrawable().apply {
        setColor(color)
        cornerRadius = dp(radius).toFloat()
    }

    private fun dp(value: Int) = (value * resources.displayMetrics.density).roundToInt()
    private fun meters(value: Float) = String.format(Locale.forLanguageTag("ru-RU"), "%.2f", value)
}

internal class ScanReticle(context: Context) : View(context) {
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.rgb(112, 220, 184)
        style = Paint.Style.STROKE
    }

    override fun onDraw(canvas: Canvas) {
        val x = width / 2f
        val y = height / 2f
        val radius = minOf(x, y) * .68f
        paint.strokeWidth = radius / 9f
        canvas.drawCircle(x, y, radius, paint)
        canvas.drawLine(x - radius * .4f, y, x + radius * .4f, y, paint)
        canvas.drawLine(x, y - radius * .4f, x, y + radius * .4f, paint)
    }
}
