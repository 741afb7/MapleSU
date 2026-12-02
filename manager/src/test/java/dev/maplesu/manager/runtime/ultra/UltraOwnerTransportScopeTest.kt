package dev.maplesu.manager.runtime.ultra

import android.content.Context
import android.content.ContextWrapper
import android.content.SharedPreferences
import android.content.pm.ApplicationInfo
import dev.maplesu.manager.compat.ultraPreferences
import dev.maplesu.manager.modules.UltraRootKeyStore
import dev.maplesu.manager.runtime.PageReadDeadline
import dev.maplesu.manager.runtime.HookRootExecutor
import dev.maplesu.manager.runtime.authorization.AuthorizationSnapshot
import dev.maplesu.manager.workmode.superuser.SuperuserMirrors
import dev.maplesu.manager.runtime.authorization.SuperuserControl
import dev.maplesu.manager.runtime.authorization.SuCodes
import dev.maplesu.manager.workmode.ActivationSource
import dev.maplesu.manager.workmode.ModeActivation
import dev.maplesu.manager.workmode.ModeRuntime
import dev.maplesu.manager.workmode.WorkMode
import dev.maplesu.manager.workmode.detect.ModeState
import java.io.File
import java.lang.reflect.Proxy
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.runBlocking
import org.junit.Assert.*
import org.junit.Test
import sun.misc.Unsafe

/** Only Android storage/process state and the SDK boundary are fixtures; scope/resolve/tool execute. */
class UltraOwnerTransportScopeTest {
    private class OwnerContext private constructor() : ContextWrapper(null) {
        lateinit var info: ApplicationInfo
        lateinit var folder: File
        lateinit var preferences: (String) -> SharedPreferences
        override fun getApplicationContext(): Context = this
        override fun getApplicationInfo(): ApplicationInfo = info
        override fun getPackageName(): String = "dev.maplesu.manager"
        override fun getFilesDir(): File = File(folder, "files")
        override fun getNoBackupFilesDir(): File = File(folder, "no-backup")
        override fun getDataDir(): File = folder
        override fun createDeviceProtectedStorageContext(): Context = this
        override fun getSharedPreferences(name: String, mode: Int): SharedPreferences = preferences(name)
    }

    private fun preferences(): SharedPreferences {
        val values = mutableMapOf<String, Any>()
        return Proxy.newProxyInstance(SharedPreferences::class.java.classLoader,
            arrayOf(SharedPreferences::class.java)) { _, method, args ->
            when (method.name) {
                "getAll" -> values.toMap()
                "contains" -> values.containsKey(args[0])
                "getString", "getBoolean", "getInt", "getLong", "getFloat", "getStringSet" ->
                    values[args[0]] ?: args[1]
                "edit" -> {
                    val pending = mutableMapOf<String, Any?>()
                    var clear = false
                    Proxy.newProxyInstance(SharedPreferences.Editor::class.java.classLoader,
                        arrayOf(SharedPreferences.Editor::class.java)) { editor, edit, arguments ->
                        when (edit.name) {
                            "putString", "putBoolean", "putInt", "putLong", "putFloat", "putStringSet" -> {
                                pending[arguments[0] as String] = arguments[1]
                                editor
                            }
                            "remove" -> { pending[arguments[0] as String] = null; editor }
                            "clear" -> { clear = true; editor }
                            "commit", "apply" -> {
                                if (clear) values.clear()
                                for ((key, value) in pending) {
                                    if (value == null) values.remove(key) else values[key] = value
                                }
                                if (edit.name == "commit") true else null
                            }
                            else -> error("Unexpected preference editor: ${edit.name}")
                        }
                    }
                }
                else -> error("Unexpected preferences: ${method.name}")
            }
        } as SharedPreferences
    }

    private inner class Fixture(rootVerified: Boolean) : AutoCloseable {
        private val unsafe = Unsafe::class.java.getDeclaredField("theUnsafe")
            .apply { isAccessible = true }.get(null) as Unsafe
        val boot = "11111111-2222-4333-8444-555555555555"
        val owner = UltraRuntimeClient.ManagerOwnerIdentity(android.os.Process.myUid(), 42, "ab".repeat(16))
        private val modeField = ModeRuntime::class.java.getDeclaredField("current").apply { isAccessible = true }
        private val bootField = UltraEnvironmentAutoSetup::class.java.getDeclaredField("processBootId").apply { isAccessible = true }
        private val probeBootField = UltraEnvironmentProbe::class.java.getDeclaredField("snapshotBootId").apply { isAccessible = true }
        private val snapshotsField = UltraEnvironmentProbe::class.java.getDeclaredField("snapshots").apply { isAccessible = true }
        private val revisionField = UltraEnvironmentProbe::class.java.getDeclaredField("revision").apply { isAccessible = true }
        private val savedMode = modeField.get(null)
        private val savedBoot = bootField.get(null)
        private val savedProbeBoot = probeBootField.get(null)
        private val savedRevision = revisionField.get(null)
        @Suppress("UNCHECKED_CAST")
        private val snapshots = snapshotsField.get(null) as MutableStateFlow<UltraEnvironmentProbe.Snapshot>
        private val savedSnapshot = snapshots.value
        val context: Context = (unsafe.allocateInstance(OwnerContext::class.java) as OwnerContext).apply {
            info = (unsafe.allocateInstance(ApplicationInfo::class.java) as ApplicationInfo).apply {
                uid = owner.fullUid
                sourceDir = "/fixture/manager/base.apk"
            }
            folder = File(System.getProperty("java.io.tmpdir"), "owner-scope-${System.nanoTime()}")
            val stores = mutableMapOf<String, SharedPreferences>()
            preferences = { name -> stores.getOrPut(name, this@UltraOwnerTransportScopeTest::preferences) }
        }

        init {
            modeField.set(null, ModeActivation.Active(WorkMode.LITE, boot, ActivationSource.TEST_OVERRIDE,
                ModeState.MODE_A_ACTIVE, 1))
            bootField.set(null, boot)
            probeBootField.set(null, boot)
            UltraEnvironmentProbe.publishSnapshot(UltraEnvironmentProbe.Snapshot(UltraEnvironmentProbe.State.Fault,
                kernelRootVerified = rootVerified, managerOwnerIdentity = owner, sdkChannelAvailable = true,
                observedBootId = boot, detail = "ORIGINAL_COMPONENT_FAILURE"))
        }

        fun capture(current: () -> Boolean = { true }): UltraAuthorization.Scope? =
            UltraAuthorization.captureOwnerScope(context, owner, current)

        fun changeBoot() = bootField.set(null, "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee")
        fun changeActivation() = modeField.set(null, (ModeRuntime.activation as ModeActivation.Active).copy(activatedAtMillis = 2))

        override fun close() {
            revisionField.set(null, savedRevision)
            snapshots.value = savedSnapshot
            probeBootField.set(null, savedProbeBoot)
            bootField.set(null, savedBoot)
            modeField.set(null, savedMode)
        }
    }

    @Test fun currentSignedOwnerCanSelectScopeAfterAnIndependentRootHealthFailure() = Fixture(false).use { fixture ->
        val scope = fixture.capture()
        assertNotNull("Root health is not owner transport identity", scope)
        assertTrue(scope!!.current())
        val snapshot = UltraEnvironmentProbe.currentSnapshot(fixture.context)
        assertEquals(fixture.owner, snapshot.managerOwnerIdentity)
        assertEquals(UltraEnvironmentProbe.State.Fault, snapshot.state)
        assertFalse(snapshot.kernelRootVerified)
        assertFalse(snapshot.rootAvailable)
    }

    @Test fun authorityResolutionSelectsCurrentOwnerInsteadOfDiscardingItsActualSdkAttempt() = Fixture(false).use { fixture ->
        val resolution = SuperuserControl.resolve(fixture.context)
        assertTrue("Expected OwnerSdk, got $resolution", resolution is SuperuserControl.Resolution.OwnerSdk)
        assertTrue((resolution as SuperuserControl.Resolution.OwnerSdk).scope.current())
        assertFalse(UltraEnvironmentProbe.currentSnapshot(fixture.context).rootAvailable)
    }

    @Test fun resolvedOwnerPreservesOriginalRootFailureInsteadOfAGenericMissingTransport() = Fixture(false).use { fixture ->
        val resolution = SuperuserControl.resolve(fixture.context)
        assertTrue(resolution is SuperuserControl.Resolution.OwnerSdk)
        val scope = (resolution as SuperuserControl.Resolution.OwnerSdk).scope
        UltraRuntimeClient::class.java.getDeclaredField("loadFailure").apply { isAccessible = true }
            .set(scope.client, null)
        var calls = 0
        UltraRuntimeClient::class.java.getDeclaredField("rootCommands").apply { isAccessible = true }
            .set(scope.client, RootScriptRunner { calls++; SuExecResult(-1, "partial", timedOut = true) })
        val read = SuperuserControl.snapshotDetailed(fixture.context, scope)
        assertNull(read.snapshot)
        assertEquals(SuCodes.SU_TRANSPORT_UNAVAILABLE, read.code)
        assertEquals("ULTRA_ROOT_FAILED:MAPLESU_ROOT_COMMAND_TIMEOUT;sdkCode=-1001", read.detail)
        assertEquals(1, calls)
        assertEquals(fixture.owner, UltraEnvironmentProbe.currentSnapshot(fixture.context).managerOwnerIdentity)
        assertFalse(UltraEnvironmentProbe.currentSnapshot(fixture.context).rootAvailable)
    }

    @Test fun expiredOwnerAuthorityReadKeepsDeadlineReceiptAndSubmitsNoRoot() = Fixture(false).use { fixture ->
        val resolution = SuperuserControl.resolve(fixture.context)
        assertTrue(resolution is SuperuserControl.Resolution.OwnerSdk)
        val scope = (resolution as SuperuserControl.Resolution.OwnerSdk).scope
        var calls = 0
        UltraRuntimeClient::class.java.getDeclaredField("rootCommands").apply { isAccessible = true }
            .set(scope.client, RootScriptRunner { calls++; error("Expired Root submitted") })
        val read = runBlocking(PageReadDeadline.context(0)) { SuperuserControl.snapshotDetailed(fixture.context, scope) }
        assertEquals(SuCodes.SU_TRANSPORT_UNAVAILABLE, read.code)
        assertEquals("ULTRA_ROOT_FAILED:MAPLESU_SDK_DEADLINE_EXCEEDED", read.detail)
        assertEquals(0, calls)
    }

    @Test fun verifiedRootOwnerStillCapturesItsOriginalScope() = Fixture(true).use { fixture ->
        assertTrue(fixture.capture()!!.current())
    }

    @Test fun foreignFullUidNeverSelectsTheOwnerTransport() = Fixture(true).use { fixture ->
        assertNull(UltraAuthorization.captureOwnerScope(fixture.context,
            fixture.owner.copy(fullUid = fixture.owner.fullUid + 100000)) { true })
    }

    @Test fun sameUidEpochOrHostChangesReachTheActualSdkFailure() = Fixture(true).use { fixture ->
        for (owner in listOf(fixture.owner.copy(epoch = fixture.owner.epoch + 1),
            fixture.owner.copy(hostInstance = "cd".repeat(16)))) {
            val scope = requireNotNull(UltraAuthorization.captureOwnerScope(fixture.context, owner) { true })
            UltraRuntimeClient::class.java.getDeclaredField("loadFailure").apply { isAccessible = true }
                .set(scope.client, null)
            var calls = 0
            UltraRuntimeClient::class.java.getDeclaredField("rootCommands").apply { isAccessible = true }
                .set(scope.client, RootScriptRunner { calls++; SuExecResult(-1, "partial", timedOut = true) })
            val read = SuperuserControl.snapshotDetailed(fixture.context, scope)
            assertNull(read.snapshot)
            assertEquals(SuCodes.SU_TRANSPORT_UNAVAILABLE, read.code)
            assertEquals("ULTRA_ROOT_FAILED:MAPLESU_ROOT_COMMAND_TIMEOUT;sdkCode=-1001", read.detail)
            assertEquals(1, calls)
        }
    }

    @Test fun changedCallerScopeStillStopsBeforeAnSdkAttempt() = Fixture(true).use { fixture ->
        assertNull(fixture.capture { false })
    }

    @Test fun capturedOwnerRemainsBoundToTheSameBoot() = Fixture(true).use { fixture ->
        val scope = fixture.capture()!!
        fixture.changeBoot()
        assertFalse(scope.current())
        assertTrue(requireNotNull(fixture.capture()).current())
    }

    @Test fun capturedOwnerRemainsBoundToTheSameActivationReference() = Fixture(true).use { fixture ->
        val scope = fixture.capture()!!
        fixture.changeActivation()
        assertFalse(scope.current())
        assertTrue(requireNotNull(fixture.capture()).current())
    }

    @Test fun removalMarkerStillRevokesTheCapturedOwnerScope() = Fixture(true).use { fixture ->
        val scope = fixture.capture()!!
        UltraRootKeyStore.recordRemoval(fixture.context, permanent = true)
        assertFalse(scope.current())
        assertTrue(requireNotNull(fixture.capture()).current())
        assertEquals("SU_AUTH_BLOCKED:SUSPENDED", UltraAuthorization.prepareExplicitMutation(fixture.context).blockedCode)
    }

    @Test fun bootSessionObservationDoesNotRevokeTheCapturedOwnerScope() = Fixture(true).use { fixture ->
        val scope = fixture.capture()!!
        val session = UltraBootSdkSession.create(fixture.boot)!!
        assertTrue(fixture.context.ultraPreferences("maplesu-boot-sdk", Context.MODE_PRIVATE).edit()
            .putString("session", session.encode()).commit())
        assertTrue(scope.current())
    }

    @Test fun interruptedCallerStillStopsBeforeAnSdkAttempt() = Fixture(true).use { fixture ->
        try {
            Thread.currentThread().interrupt()
            assertNull(fixture.capture())
        } finally {
            Thread.interrupted()
        }
    }

    @Test fun currentOwnerRootFailureStillSelectsTheUltraMirror() = Fixture(false).use { f ->
        assertTrue(UltraAuthorization.isActive(f.context))
        assertFalse(HookRootExecutor.production(f.context).available())
        assertNull(UltraSdkSession.current(f.context))
        assertNotNull(f.capture())
        val mirror = SuperuserMirrors.current(f.context)
        assertEquals("ULTRA_ALLOWLIST", mirror.backend)
    }

    @Test fun ownerOnlyMirrorKeepsAnUnavailableSdkReadAsFailure() = Fixture(false).use { f ->
        assertTrue(UltraAuthorization.isActive(f.context))
        assertFalse(HookRootExecutor.production(f.context).available())
        assertNull(UltraSdkSession.current(f.context))
        val mirror = SuperuserMirrors.current(f.context)
        val applied = mirror.apply(AuthorizationSnapshot.empty())
        assertFalse("backend=${mirror.backend} detail=${applied.detail}", applied.ok)
    }
}
