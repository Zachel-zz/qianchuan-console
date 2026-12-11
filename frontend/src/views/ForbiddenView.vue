<template>
  <div class="forbidden">
    <div class="forbidden__card">
      <div class="forbidden__code">403</div>
      <h1 class="forbidden__title">当前角色没有该功能权限</h1>
      <p class="forbidden__desc">
        权限由管理员在「员工管理」中按职能分配，接口层同样会拒绝越权请求。
      </p>
      <div class="forbidden__actions">
        <el-button type="primary" @click="router.replace(auth.landingPath)">
          返回可用页面
        </el-button>
        <el-button @click="logout">切换账号</el-button>
      </div>
    </div>
  </div>
</template>

<script setup>
import { useRouter } from 'vue-router'
import { useAuthStore } from '@/stores/auth'

const router = useRouter()
const auth = useAuthStore()

const logout = () => {
  auth.logout()
  router.replace({ name: 'login' })
}
</script>

<style scoped>
.forbidden {
  min-height: 100vh;
  display: grid;
  place-items: center;
  background: var(--qc-bg);
  padding: 24px;
}

.forbidden__card {
  background: #fff;
  border: 1px solid var(--qc-line);
  border-radius: 18px;
  box-shadow: var(--qc-shadow);
  padding: 48px 44px;
  text-align: center;
  max-width: 520px;
}

.forbidden__code {
  font-size: 56px;
  font-weight: 700;
  letter-spacing: -0.04em;
  color: var(--qc-primary);
  opacity: 0.18;
  line-height: 1;
  margin-bottom: 8px;
}

.forbidden__title {
  font-size: 22px;
  margin: 0 0 12px;
}

.forbidden__desc {
  color: var(--qc-ink-2);
  font-size: 13.5px;
  line-height: 1.8;
  margin: 0 0 26px;
}

.forbidden__actions {
  display: flex;
  gap: 10px;
  justify-content: center;
}
</style>
