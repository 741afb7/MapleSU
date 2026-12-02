package com.maplesu.core.ui.viewmodel
object MainPagerConfig {
 const val PAGE_COUNT = 4
 const val LAST_PAGE_INDEX = PAGE_COUNT - 1
 fun coercePage(page: Int) = page.coerceIn(0, LAST_PAGE_INDEX)
}
