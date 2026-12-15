package dev.maplesu.manager.workmode
enum class WorkMode { LITE, KSU }
object ModeRuntime { @Volatile var active: WorkMode? = WorkMode.LITE }
