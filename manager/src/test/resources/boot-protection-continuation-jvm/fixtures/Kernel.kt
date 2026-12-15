package dev.maplesu.manager.ultrakernel
import java.io.File
object UltraKernelSpec {fun sha256(file:File)=java.security.MessageDigest.getInstance("SHA-256").digest(file.readBytes()).joinToString(""){"%02x".format(it)}}
class UltraKernelContextAssets(context:android.content.Context)
class UltraKernelOriginalRecovery(assets:UltraKernelContextAssets){fun retainSignedCandidate(a:File,b:File,c:File)=true}
