package app.bba.replay.court

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.gestures.*
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.nativeCanvas
import androidx.compose.ui.graphics.drawscope.*
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlin.math.hypot
import kotlin.math.roundToInt

@Composable
internal fun CourtEditor(
    image: ImageBitmap,
    width: Int,
    height: Int,
    points: List<Point>,
    reset: Int,
    canvasHeight: Dp = 320.dp,
    onPoints: (List<Point>) -> Unit,
) {
    val labelPaint = remember {
        android.graphics.Paint(android.graphics.Paint.ANTI_ALIAS_FLAG).apply {
            color = android.graphics.Color.BLACK
            textAlign = android.graphics.Paint.Align.CENTER
            isFakeBoldText = true
        }
    }
    var size by remember { mutableStateOf(IntSize.Zero) }
    val fit = remember(size, width, height) {
        if (size.width > 0 && size.height > 0) CourtTransform.fit(width, height, size.width, size.height) else null
    }
    var transform by remember(fit, reset) { mutableStateOf(fit) }
    var dragged by remember { mutableStateOf<Int?>(null) }
    val latestPoints by rememberUpdatedState(points)
    val update by rememberUpdatedState(onPoints)
    Canvas(
        Modifier.fillMaxWidth().height(canvasHeight).clipToBounds().onSizeChanged { size = it }
            .pointerInput(fit, reset) {
                val initial = fit ?: return@pointerInput
                val touchRadius = 24.dp.toPx()
                awaitEachGesture {
                    val down = awaitFirstDown()
                    val start = down.position.point()
                    val view = transform ?: initial
                    val original = latestPoints
                    val nearest = original.indices.minByOrNull {
                        val pixel = view.draw(original[it])
                        hypot(pixel.x - start.x, pixel.y - start.y)
                    }
                    var handle = nearest?.takeIf {
                        val pixel = view.draw(original[it])
                        hypot(pixel.x - start.x, pixel.y - start.y) <= touchRadius
                    }
                    var multiple = false
                    var moved = false
                    var previous = start
                    try {
                        do {
                            val event = awaitPointerEvent()
                            val change = event.changes.firstOrNull { it.id == down.id }
                            val current = transform ?: initial
                            if (event.changes.count { it.pressed } > 1) {
                                multiple = true
                                handle = null
                                dragged = null
                                val focal = event.calculateCentroid(useCurrent = false)
                                val requested = event.calculateZoom()
                                if (focal != Offset.Unspecified && requested.isFinite() && requested > 0) {
                                    val factor = (current.width * requested).coerceIn(initial.width * .25, initial.width * 7) / current.width
                                    transform = current.gesture(focal.point(), event.calculatePan().point(), factor)
                                }
                                event.changes.forEach { it.consume() }
                            } else if (!multiple && change != null) {
                                val at = change.position.point()
                                if (!moved) moved = hypot(at.x - start.x, at.y - start.y) > viewConfiguration.touchSlop
                                if (moved && at != previous) {
                                    if (handle != null) {
                                        dragged = handle
                                        val delta = current.read(at) - current.read(start)
                                        update(original.toMutableList().apply { this[handle] = (original[handle] + delta).limited() })
                                    } else {
                                        transform = current.gesture(start, at - previous, 1.0)
                                    }
                                    change.consume()
                                }
                                previous = at
                                if (!change.pressed && !moved && handle == null && original.size < 4) {
                                    update(original + current.read(at).limited())
                                    change.consume()
                                }
                            }
                        } while (event.changes.any { it.pressed })
                    } finally {
                        dragged = null
                    }
                }
            },
    ) {
        drawRect(Color(0xFF091612))
        val view = transform ?: if (this.size.width >= 1f && this.size.height >= 1f) {
            CourtTransform.fit(width, height, this.size.width.roundToInt(), this.size.height.roundToInt())
        } else return@Canvas
        fun paint(current: CourtTransform) {
            drawImage(
                image, dstOffset = IntOffset(current.origin.x.roundToInt(), current.origin.y.roundToInt()),
                dstSize = IntSize(current.width.roundToInt().coerceAtLeast(1), current.height.roundToInt().coerceAtLeast(1)),
            )
            val vertices = points.map { current.draw(it).offset() }
            vertices.zipWithNext().forEach { (a, b) -> drawLine(Color(0xFFDBFF80), a, b, 2.dp.toPx()) }
            if (vertices.size == 4) drawLine(Color(0xFFDBFF80), vertices.last(), vertices.first(), 2.dp.toPx())
            vertices.forEachIndexed { index, pixel ->
                drawCircle(Color.Black, 9.dp.toPx(), pixel)
                drawCircle(if (index == dragged) Color.White else Color(0xFFDBFF80), 7.dp.toPx(), pixel)
                labelPaint.textSize = 10.sp.toPx()
                val baseline = pixel.y - (labelPaint.ascent() + labelPaint.descent()) / 2
                drawContext.canvas.nativeCanvas.drawText((index + 1).toString(), pixel.x, baseline, labelPaint)
            }
        }
        clipRect {
            paint(view)
            val selected = dragged?.let(points::getOrNull)
            if (selected != null) {
                val point = view.draw(selected)
                val radius = 42.dp.toPx()
                val lens = Offset(if (point.x < this.size.width / 2) this.size.width - radius - 10.dp.toPx()
                    else radius + 10.dp.toPx(), radius + 10.dp.toPx())
                val shape = Path().apply { addOval(Rect(center = lens, radius = radius)) }
                clipPath(shape) {
                    drawCircle(Color(0xFF091612), radius, lens)
                    paint(view.gesture(point, lens.point() - point, 2.5))
                    drawLine(Color.White, lens - Offset(13.dp.toPx(), 0f), lens + Offset(13.dp.toPx(), 0f))
                    drawLine(Color.White, lens - Offset(0f, 13.dp.toPx()), lens + Offset(0f, 13.dp.toPx()))
                }
                drawCircle(Color.White, radius, lens, style = Stroke(2.dp.toPx()))
            }
        }
    }
}

private fun Offset.point() = Point(x.toDouble(), y.toDouble())
private fun Point.offset() = Offset(x.toFloat(), y.toFloat())
