package dev.maplesu.manager.compat
fun android.content.Context.ultraPreferences(name: String,mode:Int)=getSharedPreferences(name,mode)
object UltraStateStorage { fun flash(file:java.io.File)=file }
