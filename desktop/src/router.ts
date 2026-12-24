import { createRouter, createWebHashHistory } from 'vue-router'
import AppShell from '@/components/AppShell.vue'

export const router = createRouter({
  history: createWebHashHistory(),
  routes: [
    {
      path: '/',
      component: AppShell,
      redirect: '/cloud',
      children: [
        { path: '/cloud', name: 'Cloud', component: () => import('@/views/CloudPhoneView.vue') },
        { path: '/ios', redirect: to => ({ path: '/cloud', query: { ...to.query, os: 'ios' } }) },
        { path: '/host', name: 'Host', component: () => import('@/views/HostView.vue') },
        { path: '/image', name: 'Image', component: () => import('@/views/ImageView.vue') },
        { path: '/adi', name: 'Adi', component: () => import('@/views/AdiView.vue') },
        { path: '/proxy', name: 'Proxy', component: () => import('@/views/ProxyView.vue') },
        { path: '/resources', name: 'Resources', component: () => import('@/views/ResourcePoolView.vue') },
        { path: '/backups', name: 'Backups', component: () => import('@/views/BackupView.vue') },
        { path: '/ai-agent', redirect: '/cloud' },
        { path: '/automation', name: 'Automation', component: () => import('@/views/AutomationView.vue') },
        { path: '/plugins', name: 'Plugins', component: () => import('@/views/AutomationView.vue') },
        { path: '/frp', name: 'Frp', component: () => import('@/views/FrpView.vue') },
        { path: '/general', name: 'General', component: () => import('@/views/GeneralView.vue') }
      ]
    },
    {
      path: '/phone',
      name: 'Phone',
      component: () => import('@/views/PhoneWindowView.vue')
    }
  ]
})
