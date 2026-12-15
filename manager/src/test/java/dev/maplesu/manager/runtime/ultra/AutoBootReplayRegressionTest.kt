package dev.maplesu.manager.runtime.ultra

import android.content.Context
import android.content.ContextWrapper
import android.content.SharedPreferences
import java.io.File
import java.lang.reflect.Proxy
import org.junit.Assert.*
import org.junit.Test
import sun.misc.Unsafe

class AutoBootReplayRegressionTest {
    private class AutoPort : UltraAutoSetupAttempt.Port {
        var state = UltraEnvironmentProbe.State.Unknown
        var afterReconcileRead: (() -> Unit)? = null
        var blocked: String? = null
        var boot = "boot-1"
        var pending: String? = null
        var completed: String? = null
        var installs = 0
        var completions = 0
        var reconciliations = 0
        var reconciliationReads = 0
        var observedCompletion = false
        var completionOk = true
        var outcome = UltraEnvironmentInstaller.Outcome(true, "OK", verified = false)
        override fun blockedReason(): String? = blocked
        override fun state() = state
        override fun recordAttempt() {}
        override fun alreadySubmitted() = pending != null || completed == boot
        override fun markSubmitted(): Boolean { pending=boot; return true }
        override fun clearUnsubmitted() { pending=null }
        override fun install(): UltraEnvironmentInstaller.Outcome { installs++; return outcome }
        override fun refresh() {}
        override fun completeSubmitted(): Boolean {
            completions++
            if (!completionOk) return false
            pending=null; completed=boot; return true
        }
        override fun reconcileSubmitted(): Boolean {
            val originalPending=pending; val originalBoot=boot
            if (originalPending==null || originalPending==originalBoot) return false
            fun current() = blockedReason()==null && pending==originalPending && boot==originalBoot
            if (!current()) return false
            val verifiedReadback=observedCompletion
            reconciliationReads++
            afterReconcileRead?.invoke()
            if (!current()) return false
            // Like the production adapter, accept readback only in its original scope.
            reconciliations++
            return verifiedReadback && completeSubmitted()
        }
        fun run(recover: () -> UltraEnvironmentAutoSetup.Result? = { null }) = UltraAutoSetupAttempt.run(this,recover)
    }

    @Test fun submittedBootKeepsOriginalOwnershipAcrossTwoBootChanges() {
        val port=AutoPort()
        assertEquals("INSTALL_UNVERIFIED",port.run().reason)
        for (boot in listOf("boot-2","boot-3")) {
            port.boot=boot
            for (state in listOf(UltraEnvironmentProbe.State.Unknown,UltraEnvironmentProbe.State.Fault,
                UltraEnvironmentProbe.State.NotInstalled,UltraEnvironmentProbe.State.NoKey)) {
                port.state=state
                val result=port.run { error("prior submission must precede idle recovery") }
                assertEquals("INSTALL_RECONCILIATION_REQUIRED",result.reason)
                assertFalse(result.attempted); assertFalse(result.installed)
                assertEquals("boot-1",port.pending); assertEquals(1,port.installs)
            }
        }
    }

    @Test fun oldSubmissionIsCheckedBeforeIdleRecovery() {
        val port=AutoPort().apply { pending="boot-old"; boot="boot-new" }
        var idle=0
        val result=port.run { idle++; UltraEnvironmentAutoSetup.Result(true,true,"IDLE_RECOVERED") }
        assertEquals("INSTALL_RECONCILIATION_REQUIRED",result.reason)
        assertEquals(0,idle); assertEquals(0,port.installs)
    }

    @Test fun cachedRunningAloneNeverRetiresTheOriginalSubmission() {
        val port=AutoPort().apply { pending="boot-old"; boot="boot-new"; state=UltraEnvironmentProbe.State.Running }
        assertEquals("ALREADY_RUNNING",port.run().reason)
        assertEquals("boot-old",port.pending); assertEquals(0,port.completions)
        assertEquals(1,port.reconciliations); assertEquals(0,port.installs)
        port.observedCompletion=true
        assertEquals("INSTALL_RECONCILED",port.run().reason)
        assertNull(port.pending); assertEquals("boot-new",port.completed); assertEquals(0,port.installs)
    }

    @Test fun completedSdkReceiptClosesPendingButHoldsTheRebootWindow() {
        val port=AutoPort().apply { outcome=UltraEnvironmentInstaller.Outcome(true,"OK",verified=true) }
        assertTrue(port.run().installed)
        assertNull(port.pending); assertEquals("boot-1",port.completed)
        assertEquals("INSTALL_RECONCILIATION_REQUIRED",port.run().reason)
        assertEquals(1,port.installs)
    }

    @Test fun completionStoreFailureKeepsPendingWithTheRealSuccessfulResult() {
        val port=AutoPort().apply { outcome=UltraEnvironmentInstaller.Outcome(true,"OK",verified=true); completionOk=false }
        val result=port.run()
        assertTrue(result.installed); assertTrue(result.reason.contains("INSTALL_GUARD_COMPLETE_FAILED"))
        port.boot="boot-2"
        assertEquals("INSTALL_RECONCILIATION_REQUIRED",port.run().reason)
        assertEquals("boot-1",port.pending); assertEquals(1,port.installs)
    }

    @Test fun noPriorSubmissionStillEntersSdkForEveryObservation() {
        for (state in listOf(UltraEnvironmentProbe.State.Unknown,UltraEnvironmentProbe.State.Fault,
            UltraEnvironmentProbe.State.NotInstalled,UltraEnvironmentProbe.State.NoKey)) {
            val port=AutoPort().apply { this.state=state }
            assertTrue(port.run().attempted); assertEquals(1,port.installs)
        }
    }

    @Test fun knownUnsubmittedReceiptStillPermitsTheNextRealRequest() {
        val port=AutoPort().apply { outcome=UltraEnvironmentInstaller.Outcome(false,"PREPARATION_FAILED",verified=false) }
        assertTrue(port.run().attempted); assertNull(port.pending)
        port.boot="boot-2"
        assertTrue(port.run().attempted); assertEquals(2,port.installs)
    }

    @Test fun anExplicitlyUnknownSubmissionNeverCompletesTheMarker() {
        val port=AutoPort().apply { outcome=UltraEnvironmentInstaller.Outcome(true,"REPLY_UNKNOWN",verified=true,submissionUnknown=true) }
        assertFalse(port.run().installed)
        assertEquals("boot-1",port.pending); assertEquals(0,port.completions)
    }

    @Test fun runningReconciliationRechecksARealModeSwitchDuringReadback() {
        val port=AutoPort().apply {
            state=UltraEnvironmentProbe.State.Running; pending="boot-old"; observedCompletion=true
            afterReconcileRead={ blocked="SWITCH_PENDING" }
        }
        val result=port.run()
        assertEquals("SWITCH_PENDING",result.reason)
        assertEquals(1,port.reconciliationReads)
        assertEquals(0,port.reconciliations); assertEquals(0,port.completions)
        assertEquals("boot-old",port.pending); assertEquals(0,port.installs)
    }

    private class TestContext : ContextWrapper(null) {
        lateinit var values: MutableMap<String,MutableMap<String,Any?>>
        override fun getApplicationContext(): Context=this
        override fun getSharedPreferences(name:String,mode:Int):SharedPreferences=preferences(values.getOrPut(name){mutableMapOf()})
    }
    private fun context(values:MutableMap<String,MutableMap<String,Any?>>):Context {
        val field=Unsafe::class.java.getDeclaredField("theUnsafe").apply{isAccessible=true}
        return ((field.get(null) as Unsafe).allocateInstance(TestContext::class.java) as TestContext).also{it.values=values}
    }
    private fun held(name:String,values:Map<String,Any?>,boot:String):Boolean {
        val instance=Class.forName("dev.maplesu.manager.runtime.ultra.$name").getField("INSTANCE").get(null)
        val context=context(mutableMapOf((if(name=="UltraEnvironmentAutoSetup") "ultra-auto-setup" else "ultra-idle-recovery") to values.toMutableMap()))
        val method=instance.javaClass.declaredMethods.single{it.name.startsWith("submitted$") && it.parameterCount==2}
        method.isAccessible=true
        return method.invoke(instance,context,boot) as Boolean
    }
    @Test fun productionAdaptersRetainOldBootMarkersAndOnlyCurrentCompletedBoot() {
        for ((name,key) in listOf("UltraEnvironmentAutoSetup" to "submittedBootId","UltraIdleEnvironmentRecovery" to "submittedBoot")) {
            assertTrue(held(name,mapOf(key to "boot-old"),"boot-new"))
            assertTrue(held(name,mapOf("completedBootId" to "boot-new"),"boot-new"))
            assertFalse(held(name,mapOf("completedBootId" to "boot-old"),"boot-new"))
            for(value in listOf(null,"",7,false,setOf("boot-old"))) assertFalse(held(name,mapOf(key to value),"boot-new"))
        }
    }

    @Test fun productionCompletionChecksTheOriginalMarkerAndRecordsCurrentBoot() {
        for ((name,prefs,key) in listOf(Triple("UltraEnvironmentAutoSetup","ultra-auto-setup","submittedBootId"),
            Triple("UltraIdleEnvironmentRecovery","ultra-idle-recovery","submittedBoot"))) {
            val instance=Class.forName("dev.maplesu.manager.runtime.ultra.$name").getField("INSTANCE").get(null)
            val complete=instance.javaClass.declaredMethods.single{it.name.startsWith("completeSubmitted") && it.parameterCount==3}
            complete.isAccessible=true
            val stored=mutableMapOf(prefs to mutableMapOf<String,Any?>(key to "boot-original"))
            val app=context(stored)
            assertFalse(complete.invoke(instance,app,"changed-marker","boot-new") as Boolean)
            assertEquals("boot-original",stored.getValue(prefs)[key])
            assertTrue(complete.invoke(instance,app,"boot-original","boot-new") as Boolean)
            assertNull(stored.getValue(prefs)[key]); assertEquals("boot-new",stored.getValue(prefs)["completedBootId"])
        }
    }

    @Test fun completedIdleStillHoldsTheRealUpgradeAndRepairConsumerThisBoot() {
        val bootField=UltraEnvironmentAutoSetup::class.java.getDeclaredField("processBootId").apply{isAccessible=true}
        val original=bootField.get(null)
        val upgrade=UltraEnvironmentUpgrade::class.java.getDeclaredMethod("submittedThisBoot",Context::class.java).apply{isAccessible=true}
        try {
            bootField.set(null,"boot-current")
            for ((stored,expected) in listOf("boot-current" to true,"boot-old" to false)) {
                val app=context(mutableMapOf("ultra-idle-recovery" to mutableMapOf("completedBootId" to stored)))
                assertEquals(expected,UltraIdleEnvironmentRecovery.submittedThisBoot(app))
                assertEquals(expected,upgrade.invoke(UltraEnvironmentUpgrade,app))
            }
            val automatic=context(mutableMapOf("ultra-auto-setup" to mutableMapOf("submittedBootId" to "boot-old")))
            assertFalse(upgrade.invoke(UltraEnvironmentUpgrade,automatic) as Boolean)
        } finally { bootField.set(null,original) }
    }

    @Test fun runningAdapterRechecksTheFullLifecycleBeforePersistAndEachMarkerCompletion() {
        val relative="src/main/java/dev/maplesu/manager/runtime/ultra/UltraEnvironmentAutoSetup.kt"
        val source=System.getProperty("maplesu.autoSetupSource")?.let(::File)
            ?: listOf(File(relative),File("manager/$relative")).first{it.isFile}
        val text=source.readText().replace("\r\n","\n")
        val port=text.substringAfter("val port = object : UltraAutoSetupAttempt.Port {")
            .substringBefore("val result = try")
        assertTrue(port.contains("UltraEnvironmentAutoSetup.reconcileSubmitted(appContext, bootId, client) { blockedReason() == null }"))
        val body=text.substringAfter("private fun reconcileSubmitted(")
            .substringBefore("private fun completeSubmitted(").replace(Regex("\\s+"), " ")
        assertTrue(body.contains("environmentUpgradeTransactionLock.withPageDeadline"))
        assertTrue(body.contains("fun originalCurrent() = current() && currentBootId() == bootId &&"))
        assertTrue(body.contains("prefs.all[KEY_SUBMITTED_BOOT] == pending && UltraIdleEnvironmentRecovery.submittedBoot(context) == idle"))
        assertTrue(body.contains("if (!originalCurrent()) return@withPageDeadline false"))
        assertTrue(body.contains("val observation = UltraInstalledIdentityProbe.readAndVerify(context, client) if (!originalCurrent()"))
        assertTrue(body.contains("val state = client.environmentState() if (!originalCurrent()"))
        assertTrue(body.contains("if (!originalCurrent() || !UltraInstalledIdentityProbe.persist(context, observation.identity) || !originalCurrent()) return@withPageDeadline false"))
        assertTrue(body.contains("originalCurrent() && completeSubmitted(context, pending!!, bootId)"))
        assertTrue(body.contains("current() && UltraIdleEnvironmentRecovery.completeSubmitted(context, idle!!, bootId)"))
        val adapter=text.substringAfter("val port = object : UltraAutoSetupAttempt.Port {")
            .substringBefore("override fun state()")
        assertTrue(adapter.contains("!scopeCurrent() -> \"SDK_IDENTITY_SCOPE_CHANGED\""))
        assertTrue(adapter.contains("currentBootId() != bootId -> \"BOOT_CHANGED\""))
        assertTrue(adapter.contains("UltraEnvironmentAutoSetup.blockedReason(appContext)"))
        assertTrue(text.substringAfter("internal fun blockedReason(")
            .substringBefore("internal fun hasPostBootUltraSwitchRecovery")
            .contains("WorkModeSwitchSession.executing -> \"SWITCH_PENDING\""))
    }
    companion object {
        private fun preferences(values:MutableMap<String,Any?>):SharedPreferences {
            val editor=Proxy.newProxyInstance(SharedPreferences.Editor::class.java.classLoader,arrayOf(SharedPreferences.Editor::class.java)){proxy,method,args ->
                when {
                    method.name=="commit" -> true
                    method.name=="apply" -> Unit
                    method.name=="remove" -> proxy.also{values.remove(args[0])}
                    method.name=="clear" -> proxy.also{values.clear()}
                    method.name.startsWith("put") -> proxy.also{values[args[0] as String]=args[1]}
                    else -> error(method.name)
                }
            } as SharedPreferences.Editor
            return Proxy.newProxyInstance(SharedPreferences::class.java.classLoader,arrayOf(SharedPreferences::class.java)){_,method,args ->
                when(method.name) {
                    "getAll" -> values.toMap()
                    "contains" -> values.containsKey(args[0])
                    "edit" -> editor
                    "getString" -> values[args[0]] ?: args[1]
                    "getBoolean" -> values[args[0]] ?: args[1]
                    else -> error(method.name)
                }
            } as SharedPreferences
        }
    }
}
