import { createRouter, createWebHistory } from 'vue-router'

import Overview from '@/views/Overview.vue'
import RedTideDispatchView from '@/views/RedTideDispatchView.vue'
import WorkbenchView from '@/views/WorkbenchView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'overview', component: Overview },
    // 专用页面必须在通用模块路由之前，否则会被 /:moduleKey 抢先匹配。
    { path: '/red_tide_dispatch', name: 'red-tide-dispatch', component: RedTideDispatchView },
    { path: '/:moduleKey', name: 'module', component: WorkbenchView, props: true },
  ],
})

export default router
