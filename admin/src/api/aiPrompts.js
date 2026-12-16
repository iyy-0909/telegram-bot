import axios from "axios"
import { API } from "./base"
import { aiPromptApi } from "../../../frontend-shared/aiPromptApi.mjs"

export const aiPromptsApi = aiPromptApi(axios, API)
export const {
  getAiCommonRules, updateAiCommonRules, getAiPrompts, getAiPromptPresets, previewAiRewrite,
  createAiPrompt, updateAiPrompt, setDefaultAiPrompt, deleteAiPrompt,
} = aiPromptsApi
