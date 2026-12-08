package dev.madquest.scan

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class HeadPanelSlideTest {
    @Test fun glidesToTheEdgeAndReturnsWhenReleased() {
        val slide = HeadPanelSlide()
        assertEquals(0f, slide.update(0, left = true, right = false))
        val firstStep = slide.update(16_000_000L, left = true, right = false)
        assertTrue(firstStep in -20f..-5f)
        for (frame in 2..29) slide.update(frame * 16_000_000L, left = true, right = false)
        assertEquals(-62f, slide.update(480_000_000L, left = true, right = false))
        assertTrue(slide.update(496_000_000L, left = false, right = false) in -62f..-40f)
        for (frame in 32..60) slide.update(frame * 16_000_000L, left = false, right = false)
        assertEquals(0f, slide.update(976_000_000L, left = false, right = false))
    }

    @Test fun resetClearsOffsetAndBothDirectionsCancel() {
        val slide = HeadPanelSlide()
        slide.update(0, left = false, right = true)
        assertTrue(slide.update(16_000_000L, left = false, right = true) > 0f)
        slide.reset()
        assertEquals(0f, slide.update(32_000_000L, left = true, right = true))
        assertEquals(0f, slide.update(48_000_000L, left = true, right = true))
    }
}
