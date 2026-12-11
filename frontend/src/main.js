import { createApp } from 'vue'
import { ElLoading } from 'element-plus'
import * as ElementPlusIconsVue from '@element-plus/icons-vue'
import { createPinia } from 'pinia'

import App from './App.vue'
import router from './router'
import { permissionDirective } from './directives/permission'

// 命令式组件在按需引入下需手动带样式（模板组件由 unplugin 自动导入样式）
import 'element-plus/es/components/message/style/css'
import 'element-plus/es/components/message-box/style/css'
import 'element-plus/es/components/loading/style/css'
import './styles/index.css'

const app = createApp(App)

for (const [name, component] of Object.entries(ElementPlusIconsVue)) {
  app.component(name, component)
}

app.use(createPinia())
app.use(router)
// v-loading 指令
app.use(ElLoading)
app.directive('permission', permissionDirective)
app.mount('#app')
