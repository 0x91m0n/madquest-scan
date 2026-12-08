package dev.madquest.scan

import java.nio.ByteBuffer
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.PI
import kotlin.math.sin

class FrameQualityTest {
    @Test fun sharpTexturePassesWhileSmearedTextureFails() {
        val sharp = sample { x, y -> if ((x / 8 + y / 11) % 2 == 0) 58 else 203 }
        val blurred = sample { x, y ->
            (128 + 16 * sin(x * PI / 32) + 16 * sin(y * PI / 32)).toInt()
        }
        assertNull(sharp.problem)
        assertNotNull(blurred.problem)
        assertTrue(sharp.sharpness > blurred.sharpness)
    }

    @Test fun dimAndClippedFramesFailEvenWithEdges() {
        assertNotNull(sample { x, _ -> if (x % 8 == 0) 170 else 12 }.problem)
        assertNotNull(sample { x, _ -> if (x % 8 == 0) 130 else 250 }.problem)
    }

    @Test fun steadyCeilingCanPassWithLittleTextureButStillNeedsUsableExposure() {
        val plain = sample { _, _ -> 160 }
        assertTrue(plain.lowDetail)
        assertNotNull(plain.problem(upward = false, steady = true))
        assertNotNull(plain.problem(upward = true, steady = false))
        assertNull(plain.problem(upward = true, steady = true))
        assertNotNull(sample { _, _ -> 235 }.problem(upward = true, steady = true))
    }

    private fun sample(pixel: (Int, Int) -> Int): FrameQuality {
        val size = 160
        val stride = size + 8
        val data = ByteBuffer.allocate(stride * size + 3)
        data.position(3)
        for (y in 0 until size) for (x in 0 until size) {
            data.put(3 + y * stride + x, pixel(x, y).toByte())
        }
        return FrameQuality.measure(data, stride, 1, size, size)
    }
}
