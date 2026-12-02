import { createRouter, createWebHistory } from 'vue-router'

import Overview from '@/views/Overview.vue'
import CitationView from '@/views/CitationView.vue'
import WorkbenchView from '@/views/WorkbenchView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'overview', component: Overview },
    { path: '/citation', name: 'citation', component: CitationView },
    { path: '/:moduleKey', name: 'module', component: WorkbenchView, props: true },
  ],
})

export default router
