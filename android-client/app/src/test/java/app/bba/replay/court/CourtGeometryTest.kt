package app.bba.replay.court

import org.junit.Assert.*
import org.junit.Test

class CourtGeometryTest {
    @Test fun fitAndGesturesRoundTripOffImageCorners() {
        val fit = CourtTransform.fit(1280, 720, 1080, 1080)
        assertEquals(Point(540.0, 388.125), fit.draw(Point(.5, .25)))
        val anchor = Point(450.0, 380.0)
        val pan = Point(21.0, -11.0)
        val next = fit.gesture(anchor, pan, 1.75)
        val movedAnchor = next.draw(fit.read(anchor))
        assertEquals(anchor.x + pan.x, movedAnchor.x, 1e-8)
        assertEquals(anchor.y + pan.y, movedAnchor.y, 1e-8)
        val corner = Point(-.12, 1.4)
        val actual = next.read(next.draw(corner))
        assertEquals(corner.x, actual.x, 1e-8)
        assertEquals(corner.y, actual.y, 1e-8)
    }

    @Test fun preservesOffImageCoordinatesAndRejectsMisorderedOrDegenerateCourts() {
        val points = listOf(Point(.30, .16), Point(.67, .19), Point(1.12, 1.18), Point(-.20, 1.2))
        assertNull(courtIssue(points))
        assertEquals(points, courtPoints(points.coordinates()))
        assertNotNull(courtIssue(listOf(points[0], points[2], points[1], points[3])))
        assertNotNull(courtIssue(points.reversed()))
        assertNotNull(courtIssue(points.toMutableList().apply { this[2] = points[1] }))
        assertNotNull(courtIssue(points.toMutableList().apply { this[0] = Point(-2.1, .16) }))
    }
}
