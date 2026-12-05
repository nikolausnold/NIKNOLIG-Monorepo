package org.elektroengel.core

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class TaskListTest {
    @Test
    fun addsTrimmedTasksAndRoundTripsStorage() {
        val added = TaskList.add(emptyList(), "  Router prüfen ") as TaskChange.Updated
        val toggled = TaskList.toggle(added.tasks, 0)
        assertEquals(listOf(AssistantTask("Router prüfen", true)), toggled)
        assertEquals(toggled, TaskList.decode(TaskList.encode(toggled)))
        assertTrue(TaskList.remove(toggled, 0).isEmpty())
    }

    @Test
    fun rejectsInvalidTextAndEnforcesLimit() {
        assertEquals(TaskChange.Invalid, TaskList.add(emptyList(), "   "))
        assertEquals(TaskChange.Invalid, TaskList.add(emptyList(), "a".repeat(121)))
        assertEquals(TaskChange.Invalid, TaskList.add(emptyList(), "a\nb"))
        val full = List(TaskList.MAX_TASKS) { AssistantTask("t$it") }
        assertEquals(TaskChange.LimitReached, TaskList.add(full, "mehr"))
    }

    @Test
    fun decodeIgnoresMalformedLines() {
        assertEquals(listOf(AssistantTask("ok")), TaskList.decode("x|bad\n\no|ok\nd|"))
    }
}
