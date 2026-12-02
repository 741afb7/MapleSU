package com.maplesu.core.ui.screen.home

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.expandVertically
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.shrinkVertically
import androidx.compose.runtime.Composable
import androidx.compose.runtime.Immutable
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import com.maplesu.core.R
import com.maplesu.core.ui.LocalUiMode
import com.maplesu.core.ui.UiMode
import com.maplesu.core.ui.component.WarningLevel
import com.maplesu.core.ui.component.dialog.rememberConfirmDialog
import com.maplesu.core.ui.component.material.WarningCard as MaterialWarningCard
import com.maplesu.core.ui.component.miuix.WarningCard as MiuixWarningCard
import com.maplesu.core.ui.screen.settings.UltraEnvironmentInstallPanel
import com.maplesu.core.ui.screen.settings.UltraEnvironmentUpdatePanel
import com.maplesu.core.ui.screen.settings.rememberUltraEnvironmentUpdateClick
import dev.maplesu.manager.runtime.ultra.EnvVersion
import dev.maplesu.manager.runtime.ultra.UltraEnvUpgrade

@Immutable
data class HomeSdkNoticeState(val message: String, val enabled: Boolean, val onClick: () -> Unit)

/** Unknown identity, a changed build label, and an ongoing write are not version updates. */
internal fun homeSdkVersionUpdate(upgrade: UltraEnvUpgrade): UltraEnvUpgrade.Available? {
    val available = upgrade as? UltraEnvUpgrade.Available ?: return null
    val installed = EnvVersion.parse(available.from) ?: return null
    val bundled = EnvVersion.parse(available.to) ?: return null
    return available.takeIf { bundled > installed }
}

@Composable
internal fun rememberHomeSdkNotice(
    panel: UltraEnvironmentUpdatePanel,
    installation: UltraEnvironmentInstallPanel,
    visible: Boolean,
): HomeSdkNoticeState? {
    val onUpgrade = rememberUltraEnvironmentUpdateClick(panel)
    val installDialog = rememberConfirmDialog(onConfirm = installation::install)
    val installTitle = stringResource(R.string.home_sdk_install_confirm_title)
    val installMessage = stringResource(R.string.home_sdk_install_confirm_message)
    val installAction = stringResource(R.string.home_sdk_install_confirm_action)
    if (!visible) return null
    val available = homeSdkVersionUpdate(panel.upgrade)
    if (available != null) {
        return HomeSdkNoticeState(
            stringResource(R.string.home_sdk_update_notice, available.from, available.to),
            enabled = !panel.busy && !installation.busy,
            onClick = onUpgrade,
        )
    }
    val bundled = panel.bundledVersion?.takeIf(String::isNotBlank)
    if (!panel.installationMissing || bundled == null) return null
    return HomeSdkNoticeState(
        stringResource(R.string.home_sdk_install_notice, bundled),
        enabled = !panel.busy && !installation.busy,
        onClick = {
            installDialog.showConfirm(title = installTitle, content = installMessage, confirm = installAction)
        },
    )
}

/** Same compact treatment as the public beta line, directly below the status artwork. */
@Composable
internal fun HomeSdkNotice(notice: HomeSdkNoticeState?, modifier: Modifier = Modifier) {
    var lastMessage by remember { mutableStateOf(notice?.message.orEmpty()) }
    if (notice != null) SideEffect { lastMessage = notice.message }
    AnimatedVisibility(
        visible = notice != null,
        enter = fadeIn() + expandVertically(),
        exit = shrinkVertically() + fadeOut(),
    ) {
        val message = notice?.message ?: lastMessage
        val action = if (notice?.enabled == true) notice.onClick else null
        val bannerModifier = modifier.testTag("home_sdk_update_notice")
        when (LocalUiMode.current) {
            UiMode.Material -> MaterialWarningCard(message, bannerModifier, WarningLevel.Warning, action)
            UiMode.Miuix -> MiuixWarningCard(message, bannerModifier, WarningLevel.Warning, action)
        }
    }
}
