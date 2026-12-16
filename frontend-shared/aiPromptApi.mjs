export function aiPromptApi(http, base = "") {
  const prompts = base + "/api/ai/prompts"
  const commonRules = base + "/api/ai/common-rules"
  return {
    getAiCommonRules: () => http.get(commonRules),
    updateAiCommonRules: data => http.put(commonRules, data),
    getAiPrompts: () => http.get(prompts),
    getAiPromptPresets: () => http.get(prompts + "/presets"),
    previewAiRewrite: data => http.post(prompts + "/preview", data, { timeout: 620000 }),
    createAiPrompt: data => http.post(prompts, data),
    updateAiPrompt: (id, data) => http.put(prompts + "/" + id, data),
    setDefaultAiPrompt: id => http.post(prompts + "/" + id + "/default"),
    deleteAiPrompt: id => http.delete(prompts + "/" + id),
  }
}
