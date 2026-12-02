package com.maplesu.core.ui.navigation3

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.widget.Toast
import androidx.compose.ui.platform.LocalContext
import com.maplesu.core.Natives
import com.maplesu.core.ui.webui.WebUIActivity
import com.maplesu.core.ui.util.DownloadService
import com.maplesu.core.ui.screen.flash.FlashIt
import dev.maplesu.manager.modules.ModuleEnvironmentWatch
import dev.maplesu.manager.modules.ModuleWebUiLauncher
import dev.maplesu.manager.liteweb.LiteWebProxyBase
import dev.maplesu.manager.modules.webui.WebUiFailure
import dev.maplesu.manager.modules.webui.WebUiFailureReason
import kotlinx.coroutines.channels.Channel
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test
import java.io.File
import java.util.Properties
import dev.maplesu.manager.runtime.ultra.UltraSdkUpgradeRequirement

/** Runs the complete production dispatcher; Android, Compose and the SDK boundary are fixtures. */
class WebUiDeepLinkRouteJvmTest {
    private lateinit var context: Context
    private val nativeId = "maplesu:0123456789abcdef0123456789abcdef"

    @Before fun reset() {
        context = Context()
        LocalContext.current = context
        LocalNavigator.current = Navigator()
        Natives.isManager = true
        Natives.isSafeMode = false
        ModuleEnvironmentWatch.waitReason = null
        ModuleEnvironmentWatch.ready = true
        ModuleWebUiLauncher.calls.clear()
        ModuleWebUiLauncher.failure = null
        Toast.messages.clear()
        LiteWebProxyBase.url = null
        LiteWebProxyBase.calls = 0
        LiteWebProxyBase.afterRead = null
        UltraSdkUpgradeRequirement.required = false
    }

    private fun dispatch(id: String, token: String? = "fixture-token", scheme: String = "ksu") {
        val uri = Uri.Builder().scheme(scheme).authority("webui").appendQueryParameter("id", id)
        token?.let { uri.appendQueryParameter("token", it) }
        dispatchUri(uri.build())
    }

    private fun dispatchUri(uri: Uri) = dispatchIntent(Intent().setData(uri))

    private fun dispatchIntent(intent: Intent) {
        val intents = Channel<Intent>(1)
        check(intents.trySend(intent).isSuccess)
        intents.close()
        IntentDispatcher(intents)
    }

    private fun browserLink(name: String): String = Properties().apply {
        File(requireNotNull(System.getProperty("webui.links"))).inputStream().use(::load)
    }.getProperty(name)

    private fun dispatchBrowserLink(name: String) {
        val intent = Intent.parseUri(browserLink(name), Intent.URI_INTENT_SCHEME)
        dispatchUri(requireNotNull(intent.data))
    }

    @Test fun confirmedOldSdkReturnsInteractiveDeepLinksToTheUpgradeHome() {
        UltraSdkUpgradeRequirement.required = true
        dispatch(nativeId)
        assertTrue(ModuleWebUiLauncher.calls.isEmpty())
        assertTrue(context.activities.isEmpty())
        assertEquals(listOf(Route.Main), LocalNavigator.current.backStack)
    }

    @Test fun anOldSdkIntentIsConsumedAndNeverReplayedAfterUpgrade() {
        UltraSdkUpgradeRequirement.required = true
        dispatch(nativeId)
        UltraSdkUpgradeRequirement.required = false
        val empty = Channel<Intent>(1).also { it.close() }
        IntentDispatcher(empty)
        assertTrue(ModuleWebUiLauncher.calls.isEmpty())
        assertTrue(context.activities.isEmpty())
    }

    @Test fun legacyDetectionDuringTokenReadPreventsWebUiDispatch() {
        LiteWebProxyBase.url = "http://127.0.0.1:18427/x7k9f/${"a".repeat(64)}/"
        LiteWebProxyBase.afterRead = { UltraSdkUpgradeRequirement.required = true }
        dispatchBrowserLink("native")
        assertEquals(1, LiteWebProxyBase.calls)
        assertTrue(ModuleWebUiLauncher.calls.isEmpty())
        assertTrue(context.activities.isEmpty())
        assertEquals(listOf(Route.Main), LocalNavigator.current.backStack)
    }

    @Test fun realLiteWebLinksTargetOnlyTheManagerPackage() {
        for (name in listOf("script", "native")) {
            assertEquals("dev.maplesu.manager", Intent.parseUri(browserLink(name), Intent.URI_INTENT_SCHEME).`package`)
        }
    }

    @Test fun realLiteWebScriptLinkOpensTheAssetHost() {
        LiteWebProxyBase.url = "http://127.0.0.1:18427/x7k9f/${"a".repeat(64)}/"
        dispatchBrowserLink("script")
        assertEquals("real browser link must reach the script host", 1, context.activities.size)
        assertEquals("YH_YC", context.activities.single().data?.getQueryParameter("id"))
        assertTrue(ModuleWebUiLauncher.calls.isEmpty())
    }

    @Test fun realLiteWebNativeLinkPreservesSdkRouteAndExplicitOrigin() {
        LiteWebProxyBase.url = "http://127.0.0.1:18427/x7k9f/${"a".repeat(64)}/"
        dispatchBrowserLink("native")
        assertEquals(1, ModuleWebUiLauncher.calls.size)
        assertEquals(nativeId, ModuleWebUiLauncher.calls.single().moduleId)
        assertEquals(WebUiOpenOrigin.DEEP_LINK, ModuleWebUiLauncher.calls.single().origin)
        assertTrue(context.activities.isEmpty())
    }

    @Test fun rotatedWebTokenRejectsOldBrowserLink() {
        LiteWebProxyBase.url = "http://127.0.0.1:18427/x7k9f/${"b".repeat(64)}/"
        dispatchBrowserLink("script")
        assertTrue(context.activities.isEmpty())
        assertTrue(ModuleWebUiLauncher.calls.isEmpty())
    }

    @Test fun unreadableWebConfigurationDoesNotAuthorizeABrowserLink() {
        dispatchBrowserLink("script")
        assertEquals(1, LiteWebProxyBase.calls)
        assertTrue(context.activities.isEmpty())
        assertTrue(ModuleWebUiLauncher.calls.isEmpty())
    }

    @Test fun webTokenNeverAuthorizesModuleActions() {
        LiteWebProxyBase.url = "http://127.0.0.1:18427/x7k9f/${"a".repeat(64)}/"
        dispatchUri(Uri("ksu://action?id=YH_YC&webToken=${"a".repeat(64)}"))
        assertTrue(LocalNavigator.current.backStack.isEmpty())
        assertEquals(0, LiteWebProxyBase.calls)
    }

    @Test fun invalidWebTokenShapeDoesNotReadProtectedConfiguration() {
        dispatchUri(Uri("ksu://webui?id=YH_YC&webToken=wrong-token"))
        assertTrue(context.activities.isEmpty())
        assertEquals(0, LiteWebProxyBase.calls)
    }

    @Test fun browserLinkUsesItsTokenDespiteStaleManagerObservation() {
        Natives.isManager = false
        LiteWebProxyBase.url = "http://127.0.0.1:18427/x7k9f/${"a".repeat(64)}/"
        dispatchBrowserLink("script")
        assertEquals(1, context.activities.size)
        assertEquals(1, LiteWebProxyBase.calls)
    }

    @Test fun browserLinkUsesItsTokenWithoutWaitingForEnvironmentReadiness() {
        ModuleEnvironmentWatch.waitReason = "fixture-starting"
        ModuleEnvironmentWatch.ready = false
        LiteWebProxyBase.url = "http://127.0.0.1:18427/x7k9f/${"a".repeat(64)}/"
        dispatchBrowserLink("script")
        assertEquals(1, context.activities.size)
        assertEquals(1, LiteWebProxyBase.calls)
    }

    @Test fun nativeShortcutUsesSdkLauncherWithExactIdAndExplicitOrigin() {
        dispatch(nativeId)
        assertEquals("native shortcut must reach the existing SDK launcher", 1, ModuleWebUiLauncher.calls.size)
        val call = ModuleWebUiLauncher.calls.single()
        assertSame(context, call.context)
        assertEquals(nativeId, call.moduleId)
        assertEquals(WebUiOpenOrigin.DEEP_LINK, call.origin)
        assertTrue("native IDs have no KSU asset webroot", context.activities.isEmpty())
    }

    @Test fun scriptShortcutPreservesAssetHostAndDecodedModuleId() {
        val id = "fixture-module_1"
        dispatch(id)
        assertTrue(ModuleWebUiLauncher.calls.isEmpty())
        val intent = context.activities.single()
        assertEquals(WebUIActivity::class.java, intent.target)
        assertEquals("ksu", intent.data?.scheme)
        assertEquals("webui", intent.data?.host)
        assertEquals(id, intent.data?.getQueryParameter("id"))
        assertNull(intent.data?.getQueryParameter("token"))
    }

    @Test fun invalidTokenStartsNeitherHostNorSdk() {
        dispatch(nativeId, "wrong-token")
        assertTrue(context.activities.isEmpty())
        assertTrue(ModuleWebUiLauncher.calls.isEmpty())
    }

    @Test fun missingTokenStartsNeitherHostNorSdk() {
        dispatch(nativeId, null)
        assertTrue(context.activities.isEmpty())
        assertTrue(ModuleWebUiLauncher.calls.isEmpty())
    }

    @Test fun anotherSchemeStartsNeitherHostNorSdk() {
        dispatch(nativeId, scheme = "https")
        assertTrue(context.activities.isEmpty())
        assertTrue(ModuleWebUiLauncher.calls.isEmpty())
    }

    @Test fun staleManagerObservationDoesNotBlockTheSdkCall() {
        Natives.isManager = false
        dispatch(nativeId)
        assertTrue(context.activities.isEmpty())
        assertEquals(1, ModuleWebUiLauncher.calls.size)
    }

    @Test fun unknownEnvironmentDoesNotBlockTheSdkCall() {
        ModuleEnvironmentWatch.waitReason = "fixture-starting"
        ModuleEnvironmentWatch.ready = false
        dispatch(nativeId)
        assertTrue(context.activities.isEmpty())
        assertEquals(1, ModuleWebUiLauncher.calls.size)
    }

    @Test fun installNotificationReachesTheInstallerDespiteCachedEnvironmentFlags() {
        Natives.isManager = false
        Natives.isSafeMode = true
        ModuleEnvironmentWatch.waitReason = "fixture-starting"
        ModuleEnvironmentWatch.ready = false
        dispatchIntent(Intent().apply {
            action = DownloadService.ACTION_INSTALL_MODULE
            putExtra(DownloadService.EXTRA_TOKEN, "fixture-token")
            putExtra(DownloadService.EXTRA_MODULE_URI, "content://fixture/module.zip")
        })
        val route = LocalNavigator.current.backStack.single() as Route.Flash
        assertEquals("content://fixture/module.zip", (route.operation as FlashIt.FlashModules).uris.single().toString())
        assertTrue(Toast.messages.isEmpty())
    }

    @Test fun sdkFailureIsShownAndDoesNotFallBackToWrongAssetDirectory() {
        ModuleWebUiLauncher.failure = WebUiFailure(WebUiFailureReason.SDK_REJECTED, "fixture-sdk-error")
        dispatch(nativeId)
        assertEquals(1, ModuleWebUiLauncher.calls.size)
        assertTrue(context.activities.isEmpty())
        assertTrue(Toast.messages.single().contains("SDK_REJECTED: fixture-sdk-error"))
    }
}
