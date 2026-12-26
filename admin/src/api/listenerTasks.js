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

export function getListenerSendEvents(params, signal) {
  return axios.get(`${API}/api/listener-send-events`, { params, signal })
}

export function checkListenerCatchup(id, cursor) {
  const url = `${API}/api/listener-tasks/${id}/catchup-check`
  return cursor ? axios.post(url, { scan_cursor: cursor }) : axios.post(url)
}

export function catchupLatestListenerMessage(id, data = {}) {
  return axios.post(`${API}/api/listener-tasks/${id}/catchup-latest`, data)
}
