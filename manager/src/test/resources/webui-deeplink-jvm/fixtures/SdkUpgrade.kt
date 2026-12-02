package dev.maplesu.manager.runtime.ultra

/** Version-observation boundary; its production state machine has a separate actual-receipt suite. */
object UltraSdkUpgradeRequirement {
    var required = false
    fun current(): Any? = Unit.takeIf { required }
}
