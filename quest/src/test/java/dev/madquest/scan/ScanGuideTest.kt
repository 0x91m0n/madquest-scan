package dev.madquest.scan

import com.meta.spatial.core.Vector3
import org.junit.Assert.assertEquals
import org.junit.Test

class ScanGuideTest {
    @Test fun roomCoverageAcceptsTurnsInPlace() {
        val guide = ScanGuide()
        val sameSpot = Vector3(0f, 0f, 0f)
        guide.record(ScanGuide.Look(0.0, 0.0), sameSpot)
        guide.record(ScanGuide.Look(45.0, 0.0), sameSpot)
        assertEquals(2, guide.count)
    }

    @Test fun objectCoverageUsesCameraPositionsAroundTheTarget() {
        val guide = ScanGuide()
        guide.reset(ScanTarget(Vector3(0f, 0f, 0f), .85f))
        guide.record(ScanGuide.Look(180.0, 0.0), Vector3(0f, 0f, 1.5f))
        guide.record(ScanGuide.Look(125.0, 20.0), Vector3(0f, 0f, 1.5f))
        guide.record(ScanGuide.Look(90.0, 0.0), Vector3(-1.5f, 0f, 0f))
        assertEquals(8, guide.size)
        assertEquals(2, guide.count)
    }
}
