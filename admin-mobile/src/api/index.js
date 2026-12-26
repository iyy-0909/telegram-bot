import { http } from "./client"
import { aiPromptApi } from "../../../frontend-shared/aiPromptApi.mjs"
import { notificationApi } from "../../../frontend-shared/notificationApi.mjs"
import { planApi } from "../../../frontend-shared/planApi.mjs"
import { scheduledTaskApi } from "../../../frontend-shared/scheduledTaskApi.mjs"

export const notifications = notificationApi(http)
export const aiPromptsApi = aiPromptApi(http)
export const { getAiPrompts } = aiPromptsApi
export const myPlan = planApi(http)
export const scheduledTasks = scheduledTaskApi(http)

export function loginAdmin(password, username = "") {
  return http.post("/api/auth/login", { username, password })
}

export function getCaptcha() {
  return http.get("/api/auth/captcha")
}

export function registerUser(data) {
  return http.post("/api/auth/register", data)
}

export function getCurrentUser() {
  return http.get("/api/auth/me")
}

export function logoutUser() {
  return http.post("/api/auth/logout")
}

export function getStatus() {
  return http.get("/api/status")
}

export function getOperations() {
  return http.get("/api/runtime/operations")
}

export function checkTaskDelivery({ kind, id, target, bot_id }) {
  return http.post(`/api/${kind}-tasks/${id}/check-delivery`, { target, bot_id })
}

export function getRuntimeDashboard() {
  return http.get("/api/runtime/dashboard", { params: { summary: true } })
}

export function getDistributionHealth(signal) {
  return http.get("/api/runtime/distribution-health", { signal })
}

export function getControlAlerts(params = {}, signal) {
  return http.get("/api/control-alerts", { params, signal })
}

export function acknowledgeControlAlert(id) {
  return http.post(`/api/control-alerts/${id}/acknowledge`)
}

export function acknowledgeSelectedControlAlerts(ids) {
  return http.post("/api/control-alerts/acknowledge-selected", ids)
}

export function getSendSettings() {
  return http.get("/api/settings/send")
}

export function updateSendSettings(data) {
  return http.put("/api/settings/send", data)
}

export function getAiSettings() {
  return http.get("/api/settings/ai")
}

export function updateAiSettings(data) {
  return http.put("/api/settings/ai", data)
}

export function getListenerTasks() {
  return http.get("/api/listener-tasks")
}

export function checkListenerSourceSubscription(data) {
  return http.post("/api/listener-tasks/check-source-subscription", data)
}

export function createListenerTask(data) {
  return http.post("/api/listener-tasks", data)
}

export function startListenerTask(id) {
  return http.post(`/api/listener-tasks/${id}/start`)
}

export function stopListenerTask(id) {
  return http.post(`/api/listener-tasks/${id}/stop`)
}

export function updateListenerTask(id, data) {
  return http.put(`/api/listener-tasks/${id}`, data)
}

export function deleteListenerTask(id) {
  return http.delete(`/api/listener-tasks/${id}`)
}

export function checkListenerCatchup(id, cursor) {
  const url = `/api/listener-tasks/${id}/catchup-check`
  return cursor ? http.post(url, { scan_cursor: cursor }) : http.post(url)
}

export function catchupListenerTask(id, data = {}) {
  return http.post(`/api/listener-tasks/${id}/catchup-latest`, data)
}

export function getListenerSendEvents(params, signal) {
  return http.get(`/api/listener-send-events`, { params, signal })
}

export function getCloneTasks() {
  return http.get("/api/clone-tasks")
}

export function createCloneTask(data) {
  return http.post("/api/clone-tasks", data)
}

export function startCloneTask(id) {
  return http.post(`/api/clone-tasks/${id}/start`)
}

export function pauseCloneTask(id) {
  return http.post(`/api/clone-tasks/${id}/pause`)
}

export function resumeCloneTask(id) {
  return http.post(`/api/clone-tasks/${id}/resume`)
}

export function stopCloneTask(id) {
  return http.post(`/api/clone-tasks/${id}/stop`)
}

export function updateCloneTask(id, data) {
  return http.put(`/api/clone-tasks/${id}`, data)
}

export function deleteCloneTask(id) {
  return http.delete(`/api/clone-tasks/${id}`)
}

export function getCloneSendEvents(params, signal) {
  return http.get(`/api/clone-send-events`, { params, signal })
}

export function reviewCloneReceipt(taskId, eventId, data) {
  return http.post(`/api/clone-tasks/${taskId}/receipts/${eventId}/review`, data)
}

export function getBots() {
  return http.get("/api/bots")
}

export function getBotOptions() {
  return http.get("/api/options/bots")
}

export function createBot(data) {
  return http.post("/api/bots", data)
}

export function updateBot(id, data) {
  return http.put(`/api/bots/${id}`, data)
}

export function deleteBot(id) {
  return http.delete(`/api/bots/${id}`)
}

export function testBot(id) {
  return http.get(`/api/bots/${id}/test`)
}

export function getBotProfile(id) {
  return http.get(`/api/bots/${id}/profile`)
}

export function updateBotProfile(id, data) {
  return http.put(`/api/bots/${id}/profile`, data)
}

export function uploadBotProfilePhoto(id, file) {
  const formData = new FormData()
  formData.append("photo", file)
  return http.post(`/api/bots/${id}/profile/photo`, formData)
}

export function removeBotProfilePhoto(id) {
  return http.delete(`/api/bots/${id}/profile/photo`)
}

export function getBotProfilePhoto(id) {
  return http.get(`/api/bots/${id}/profile/photo`, { responseType: "blob" })
}

export function getBotDescriptionPhoto(id) {
  return http.get(`/api/bots/${id}/profile/description-photo`, { responseType: "blob" })
}

export function uploadBotDescriptionPhoto(id, file) {
  const formData = new FormData()
  formData.append("photo", file)
  return http.post(`/api/bots/${id}/profile/description-photo`, formData)
}

export function removeBotDescriptionPhoto(id) {
  return http.delete(`/api/bots/${id}/profile/description-photo`)
}

export function updateBotCommands(id, commands) {
  return http.put(`/api/bots/${id}/profile/commands`, { commands })
}

export function updateBotPrivacyPolicy(id, url) {
  return http.put(`/api/bots/${id}/profile/privacy-policy`, { url })
}

export function removeBotPrivacyPolicy(id) {
  return http.delete(`/api/bots/${id}/profile/privacy-policy`)
}

export function getChannelOptions(params = {}) {
  return http.get("/api/my-channels/options", { params })
}

export function getChannelPage(params) {
  return http.get("/api/my-channels/page", { params })
}

export function getMyChannels(params = {}) {
  return http.get("/api/my-channels", { params })
}

export function getMyChannelOverview(id) {
  return http.get(`/api/my-channels/${id}/overview`)
}

export function createMyChannel(data) {
  return http.post("/api/my-channels", data)
}

export function updateMyChannel(id, data) {
  return http.put(`/api/my-channels/${id}`, data)
}

export function deleteMyChannel(id) {
  return http.delete(`/api/my-channels/${id}`)
}

export function checkMyChannel(id) {
  return http.post(`/api/my-channels/${id}/check`)
}

export function batchCheckMyChannels(ids) {
  return http.post("/api/my-channels/batch-check", ids)
}

export function getSearchBots(params = {}) {
  return http.get("/api/search-bots", { params })
}

export function createSearchBot(data) {
  return http.post("/api/search-bots", data)
}

export function updateSearchBot(id, data) {
  return http.put(`/api/search-bots/${id}`, data)
}

export function deleteSearchBot(id) {
  return http.delete(`/api/search-bots/${id}`)
}

export function checkSearchBot(id) {
  return http.post(`/api/search-bots/${id}/check`)
}

export function getSearchBotSubmissions(params = {}) {
  return http.get("/api/search-bot-submissions", { params })
}

export function createSearchBotSubmission(data) {
  return http.post("/api/search-bot-submissions", data)
}

export function updateSearchBotSubmission(id, data) {
  return http.put(`/api/search-bot-submissions/${id}`, data)
}

export function updateSearchBotSubmissionPermissions(id, data) {
  return http.put(`/api/search-bot-submissions/${id}/permissions`, data)
}

export function getSupportBots() {
  return http.get("/api/support/bots")
}

export function createSupportBot(data) {
  return http.post("/api/support/bots", data)
}

export function updateSupportBot(id, data) {
  return http.put(`/api/support/bots/${id}`, data)
}

export function deleteSupportBot(id) {
  return http.delete(`/api/support/bots/${id}`)
}

export function testSupportBotItem(id) {
  return http.post(`/api/support/bots/${id}/test`)
}

export function uploadSupportMedia(file) {
  const formData = new FormData()
  formData.append("file", file)
  return http.post("/api/support/media/upload", formData, {
    headers: {
      "Content-Type": "multipart/form-data",
    },
  })
}

export function getContentTemplates() {
  return http.get("/api/content-templates")
}

export function getContentTemplateRules() {
  return http.get("/api/content-template-rules")
}

export function createContentTemplateRule(data) {
  return http.post("/api/content-template-rules", data)
}

export function updateContentTemplateRule(id, data) {
  return http.put(`/api/content-template-rules/${id}`, data)
}

export function deleteContentTemplateRule(id) {
  return http.delete(`/api/content-template-rules/${id}`)
}

export function createContentTemplate(data) {
  return http.post("/api/content-templates", data)
}

export function updateContentTemplate(id, data) {
  return http.put(`/api/content-templates/${id}`, data)
}

export function deleteContentTemplate(id) {
  return http.delete(`/api/content-templates/${id}`)
}

export function getAccountImpact(id) {
  return http.get(`/api/accounts/${id}/impact`)
}

export function getAccounts() {
  return http.get("/api/accounts")
}

export function getAccountOptions() {
  return http.get("/api/options/accounts")
}

export function createAccount(data) {
  return http.post("/api/accounts", data)
}

export function updateAccount(id, data) {
  return http.put(`/api/accounts/${id}`, data)
}

export function deleteAccount(id) {
  return http.delete(`/api/accounts/${id}`)
}

export function startAccountLogin(data) {
  return http.post("/api/accounts/login/start", data)
}

export function verifyAccountLogin(data) {
  return http.post("/api/accounts/login/verify", data)
}

function inboxReadOptions({ signal, etag }) {
  return {
    signal,
    headers: etag ? { "If-None-Match": etag } : {},
    validateStatus: status => (status >= 200 && status < 300) || (status === 304 && !!etag),
  }
}

export function getAccountPrivateChats(accountId, options = {}) {
  return http.get(`/api/accounts/${accountId}/private-chats`, inboxReadOptions(options))
}

export function getInboxPreferences(accountId) {
  return http.get(`/api/accounts/${accountId}/reply-settings`)
}

export function saveInboxPreferences(accountId, settings) {
  return http.put(`/api/accounts/${accountId}/reply-settings`, settings)
}

export function uploadPhraseMedia(accountId, file) {
  const data = new FormData()
  data.append("file", file)
  return http.post(`/api/accounts/${accountId}/reply-settings/media`, data, { timeout: 120000 })
}

export function getAccountPrivateMessages(accountId, peerId, options = {}) {
  return http.get(`/api/accounts/${accountId}/private-chats/${peerId}/messages`, {
    ...inboxReadOptions(options),
    params: options.polling ? { polling: true } : undefined,
  })
}

export function acknowledgePrivateMessage(accountId, peerId, messageId) {
  return http.post(`/api/accounts/${accountId}/private-chats/${peerId}/read`, { message_id: messageId })
}

export function sendAccountPrivateMessage(accountId, peerId, text, media = null) {
  return http.post(`/api/accounts/${accountId}/private-chats/${peerId}/messages`, { text, format: "text", media },
    media ? { timeout: 120000 } : {})
}

export function sendAccountPrivateMedia(accountId, peerId, file, caption = "") {
  const formData = new FormData()
  formData.append("file", file)
  formData.append("caption", caption)
  formData.append("rich", "false")
  return http.post(`/api/accounts/${accountId}/private-chats/${peerId}/media`, formData, {
    headers: {
      "Content-Type": "multipart/form-data",
    },
  })
}

export function getAccountPrivateMessageMedia(accountId, peerId, messageId, signal) {
  return http.get(`/api/accounts/${accountId}/private-chats/${peerId}/messages/${messageId}/media`, {
    responseType: "blob",
    signal,
  })
}

export function generateAccountPrivateAiReply(accountId, peerId, signal) {
  return http.post(`/api/accounts/${accountId}/private-chats/${peerId}/ai-reply`, null, { timeout: 300000, signal })
}
