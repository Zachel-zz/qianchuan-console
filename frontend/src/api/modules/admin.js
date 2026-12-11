import request from '../request'

export const fetchUsers = () => request.get('/users')
export const fetchRoles = () => request.get('/roles')
export const createUser = (payload) => request.post('/users', payload)
export const updateUser = (userId, payload) => request.patch(`/users/${userId}`, payload)
export const changeUserStatus = (userId, status) =>
  request.post(`/users/${userId}/status`, { status })
export const resetUserPassword = (userId, payload = {}) =>
  request.post(`/users/${userId}/reset-password`, payload)
export const fetchAuditLogs = (params) => request.get('/audit/logs', { params })
export const runSync = (payload) => request.post('/sync/metrics', payload)
