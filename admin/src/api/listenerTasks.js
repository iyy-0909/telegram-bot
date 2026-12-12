import axios from "axios"
import { API } from "./base"

export function getListenerTasks() {
  return axios.get(`${API}/api/listener-tasks`)
}

export function checkListenerSourceSubscription(data) {
  return axios.post(`${API}/api/listener-tasks/check-source-subscription`, data)
}

export function createListenerTask(data) {
  return axios.post(`${API}/api/listener-tasks`, data)
}

export function updateListenerTask(id, data) {
  return axios.put(`${API}/api/listener-tasks/${id}`, data)
}

export function deleteListenerTask(id) {
  return axios.delete(`${API}/api/listener-tasks/${id}`)
}

export function startListenerTask(id) {
  return axios.post(`${API}/api/listener-tasks/${id}/start`)
}

export function stopListenerTask(id) {
  return axios.post(`${API}/api/listener-tasks/${id}/stop`)
}

export function getListenerSendEvents(limit = 200, taskId = null) {
  const params = { limit }
  if (taskId) params.task_id = taskId
  return axios.get(`${API}/api/listener-send-events`, { params })
}

export function checkListenerCatchup(id) {
  return axios.post(`${API}/api/listener-tasks/${id}/catchup-check`)
}

export function catchupLatestListenerMessage(id, data = {}) {
  return axios.post(`${API}/api/listener-tasks/${id}/catchup-latest`, data)
}
