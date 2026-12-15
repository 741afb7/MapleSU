package dev.maplesu.manager.runtime
object PageReadDeadline {
 val fixtureDeadline=ThreadLocal<Long?>()
 fun currentNanos():Long?=fixtureDeadline.get()
}
