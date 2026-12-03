package org.elektroengel.core

data class AssistantTask(val text: String, val done: Boolean = false)

sealed interface TaskChange {
    data class Updated(val tasks: List<AssistantTask>) : TaskChange
    data object Invalid : TaskChange
    data object LimitReached : TaskChange
}

/** Local to-do list for Elektro-Engel; stored as one line per task (`o|text` open, `d|text` done). */
object TaskList {
    const val MAX_TASKS = 50
    const val MAX_LENGTH = 120

    fun add(tasks: List<AssistantTask>, raw: String): TaskChange {
        val text = raw.trim()
        if (text.isEmpty() || text.length > MAX_LENGTH || text.any { it.isISOControl() }) return TaskChange.Invalid
        if (tasks.size >= MAX_TASKS) return TaskChange.LimitReached
        return TaskChange.Updated(tasks + AssistantTask(text))
    }

    fun toggle(tasks: List<AssistantTask>, index: Int): List<AssistantTask> =
        tasks.mapIndexed { i, task -> if (i == index) task.copy(done = !task.done) else task }

    fun remove(tasks: List<AssistantTask>, index: Int): List<AssistantTask> =
        tasks.filterIndexed { i, _ -> i != index }

    fun encode(tasks: List<AssistantTask>): String =
        tasks.joinToString("\n") { (if (it.done) "d|" else "o|") + it.text }

    fun decode(stored: String?): List<AssistantTask> =
        stored.orEmpty().lines().mapNotNull { line ->
            val text = line.drop(2).trim()
            when {
                text.isEmpty() || text.length > MAX_LENGTH -> null
                line.startsWith("o|") -> AssistantTask(text)
                line.startsWith("d|") -> AssistantTask(text, true)
                else -> null
            }
        }.take(MAX_TASKS)
}
