package com.gravbox.mobile

import android.app.Application
import com.gravbox.mobile.data.AuditStore
import com.gravbox.mobile.data.NodeConfigStore

class GravBoxApp : Application() {
    lateinit var configStore: NodeConfigStore
        private set

    lateinit var auditStore: AuditStore
        private set

    override fun onCreate() {
        super.onCreate()
        instance = this
        configStore = NodeConfigStore(this)
        auditStore = AuditStore(this)
    }

    companion object {
        @Volatile
        lateinit var instance: GravBoxApp
            private set

        val isInitialized: Boolean
            get() = ::instance.isInitialized
    }
}
