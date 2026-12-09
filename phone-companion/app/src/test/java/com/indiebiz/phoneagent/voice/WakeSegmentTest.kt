package com.indiebiz.phoneagent.voice

import org.junit.Assert.*
import org.junit.Test

class WakeSegmentTest {
    @Test fun classifierGetsOverlappingPcmWindowsOnlyAfterShortUtterance() {
        val segment = WakeSegment()
        val quiet = ShortArray(320)
        val sound = ShortArray(320) { 4000 }
        repeat(100) { assertFalse(segment.accept(quiet)) }
        repeat(30) { assertFalse(segment.accept(sound)) }
        repeat(11) { assertFalse(segment.accept(quiet)) }
        assertTrue(segment.accept(quiet))
        val windows = mutableListOf<FloatArray>()
        assertTrue(segment.matches { windows += it.copyOf(); true })
        assertEquals(2, windows.size)
        assertEquals(19200, windows.first().size)
        assertArrayEquals(windows.first().copyOfRange(1600,19200), windows.last().copyOfRange(0,17600),0f)
        assertEquals(9600,windows.first().count { it == 4000f })
        assertFalse(segment.matches { false })
        assertFalse(segment.accept(quiet))
    }

    @Test fun singleClickAndLongSpeechDoNotWake() {
        for (length in listOf(1,105)) {
            val segment = WakeSegment()
            repeat(length) { assertFalse(segment.accept(ShortArray(320) { 3000 })) }
            repeat(25) { assertFalse(segment.accept(ShortArray(320))) }
        }
    }
}
