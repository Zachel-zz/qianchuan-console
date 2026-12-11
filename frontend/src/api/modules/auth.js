import request from '../request'

export const login = (payload) => request.post('/auth/login', payload)
export const fetchMe = () => request.get('/auth/me')
export const changePassword = (payload) => request.post('/auth/change-password', payload)
