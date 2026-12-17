package app.bba.replay.court

import kotlin.math.abs
import kotlin.math.min

internal data class Point(val x: Double, val y: Double) {
    operator fun plus(other: Point) = Point(x + other.x, y + other.y)
    operator fun minus(other: Point) = Point(x - other.x, y - other.y)
    operator fun times(scale: Double) = Point(x * scale, y * scale)
    fun insideContract() = x in -2.0..3.0 && y in -2.0..3.0
    fun limited() = Point(x.coerceIn(-2.0, 3.0), y.coerceIn(-2.0, 3.0))
}

internal data class CourtTransform(val width: Double, val height: Double, val origin: Point) {
    fun draw(point: Point) = origin + Point(point.x * width, point.y * height)
    fun read(pixel: Point) = Point((pixel.x - origin.x) / width, (pixel.y - origin.y) / height)

    fun gesture(center: Point, pan: Point, multiplier: Double): CourtTransform =
        CourtTransform(width * multiplier, height * multiplier, center + pan - (center - origin) * multiplier)

    companion object {
        fun fit(imageW: Int, imageH: Int, canvasW: Int, canvasH: Int): CourtTransform {
            require(minOf(imageW, imageH, canvasW, canvasH) > 0)
            val scale = min(canvasW.toDouble() / imageW, canvasH.toDouble() / imageH)
            val w = imageW * scale
            val h = imageH * scale
            return CourtTransform(w, h, Point((canvasW - w) / 2, (canvasH - h) / 2))
        }
    }
}

internal fun courtPoints(coordinates: List<Double>?): List<Point> =
    coordinates?.takeIf { it.size == 8 }?.chunked(2)?.map { Point(it[0], it[1]) }
        ?.takeIf { points -> points.all(Point::insideContract) }.orEmpty()

internal fun List<Point>.coordinates() = flatMap { listOf(it.x, it.y) }

internal fun courtIssue(points: List<Point>): String? {
    if (points.size != 4) return "请依次标出左上、右上、右下、左下四角。"
    if (!points.all(Point::insideContract)) return "角点坐标须在 −2 至 3 之间。"
    val turns = points.indices.map { index ->
        val edge = points[(index + 1) % 4] - points[index]
        val next = points[(index + 2) % 4] - points[(index + 1) % 4]
        edge.x * next.y - edge.y * next.x
    }
    if (turns.any { it <= 1e-6 }) return "四条边需顺时针围出完整球场，检查交叉、重合及角点顺序。"
    val (tl, tr, br, bl) = points
    if (tl.x >= tr.x || bl.x >= br.x || (tl.y + tr.y) >= (bl.y + br.y)) {
        return "请按画面左上、右上、右下、左下的顺序标点。"
    }
    val twiceArea = points.indices.sumOf { index ->
        val next = points[(index + 1) % 4]
        points[index].x * next.y - points[index].y * next.x
    }
    return if (abs(twiceArea) < 1e-4) "标定范围太小，请核对外边线。" else null
}
