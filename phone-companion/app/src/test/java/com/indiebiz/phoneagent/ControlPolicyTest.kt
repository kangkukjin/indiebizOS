package com.indiebiz.phoneagent

import org.junit.Assert.*
import org.junit.Test

class ControlPolicyTest {
    @Test fun permissionBoundary() {
        val apps = setOf("example.shop")
        assertTrue(ControlPolicy.canUse("example.shop", false, false, apps, emptySet()))
        assertFalse(ControlPolicy.canUse("example.shop", true, false, apps, emptySet()))
        assertTrue(ControlPolicy.canUse("example.shop", true, false, emptySet(), apps))
        assertFalse(ControlPolicy.canUse("example.shop", false, true, apps, apps))
        assertFalse(ControlPolicy.canUse("example.other", false, false, apps, apps))
    }

    @Test fun edgeHandleDoesNotExemptAnExpandedOrFocusedOverlay() {
        val density = 450f / 160f
        assertTrue(ControlPolicy.edgeHandle(false, true, 47, 283, density))
        assertFalse(ControlPolicy.edgeHandle(true, true, 47, 283, density))
        assertFalse(ControlPolicy.edgeHandle(false, false, 47, 283, density))
        assertFalse(ControlPolicy.edgeHandle(false, true, 360, 900, density))
        assertFalse(ControlPolicy.edgeHandle(false, true, 47, 2340, density))
        assertFalse(ControlPolicy.edgeHandle(false, true, 47, 47, density))
    }

    @Test fun scrollingCountsAsInput() {
        assertFalse(ControlPolicy.writable("ui_read_list", 0))
        assertTrue(ControlPolicy.writable("ui_read_list", 1))
        assertTrue(ControlPolicy.writable("tap", 0))
        assertFalse(ControlPolicy.writable("ui_find", 1))
    }

    @Test fun approvalStaysWithTheReviewedRoute() {
        val key = ControlPolicy.routeKey("plan", 1, "ko")
        assertNotEquals(key, ControlPolicy.routeKey("other", 1, "ko"))
        assertNotEquals(key, ControlPolicy.routeKey("plan", 2, "ko"))
        assertNotEquals(key, ControlPolicy.routeKey("plan", 1, "en"))
    }

    @Test fun replyNeedsOneLiveUnexpiredTarget() {
        assertTrue(ControlPolicy.canReply(1, 2, true, 1))
        assertFalse(ControlPolicy.canReply(2, 2, true, 1))
        assertFalse(ControlPolicy.canReply(1, 2, false, 1))
        assertFalse(ControlPolicy.canReply(1, 2, true, 0))
        assertFalse(ControlPolicy.canReply(1, 2, true, 2))
    }

    @Test fun repeatedReplyAndClockRollbackAreConservative() {
        assertFalse(ControlPolicy.duplicate(1, 0))
        assertTrue(ControlPolicy.duplicate(60_001, 1))
        assertTrue(ControlPolicy.duplicate(50, 55))
        assertFalse(ControlPolicy.duplicate(60_002, 1))
    }
}
