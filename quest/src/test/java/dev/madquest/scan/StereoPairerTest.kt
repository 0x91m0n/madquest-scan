package dev.madquest.scan

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class StereoPairerTest {
    private data class Frame(val eye: Int, val ms: Long)

    private val disposed = mutableListOf<Frame>()
    private val pairer = StereoPairer<Frame>({ it.ms * 1_000_000L }, { disposed.add(it) })

    @Test fun delayedRightFrameMatchesOlderLeftFrame() {
        val firstLeft = Frame(0, 100)
        val secondLeft = Frame(0, 133)
        val firstRight = Frame(1, 101)
        val secondRight = Frame(1, 134)
        assertNull(pairer.offer(0, firstLeft))
        assertNull(pairer.offer(0, secondLeft))
        assertEquals(firstLeft to firstRight, pairer.offer(1, firstRight))
        assertEquals(secondLeft to secondRight, pairer.offer(1, secondRight))
        assertEquals(emptyList<Frame>(), disposed)
    }

    @Test fun rejectsPairsOutsideTheTimestampLimitAndReleasesStaleFrames() {
        val left = Frame(0, 100)
        val right = Frame(1, 116)
        assertNull(pairer.offer(0, left))
        assertNull(pairer.offer(1, right))
        assertEquals(listOf(left), disposed)
        val nextLeft = Frame(0, 131)
        assertEquals(nextLeft to right, pairer.offer(0, nextLeft))
        assertEquals(listOf(left), disposed)
    }

    @Test fun pendingImagesAreBoundedAndReleasedOnPause() {
        val frames = listOf(Frame(0, 100), Frame(0, 133), Frame(0, 166))
        frames.forEach { assertNull(pairer.offer(0, it)) }
        assertEquals(frames.take(1), disposed)
        pairer.clear()
        assertEquals(frames, disposed)
        assertNull(pairer.offer(1, Frame(1, 166)))
    }
}
