package dev.maplesu.manager.workmode
data class ModeActivation(val boot: String = "same-boot")
object ModeRuntime { var activation = ModeActivation() }
