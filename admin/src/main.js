import { API } from "./api/base"
import { sourceVideoApi, videoPreviewApi } from "../../frontend-shared/videoWatermark.mjs"
import { createApp, defineComponent, h, ref } from 'vue'
import { ElButton, ElSwitch, ElMessage, ElMessageBox, ElLoading, ElInput } from 'element-plus'
import { Search } from '@element-plus/icons-vue'
import { createTableSearch } from '../../frontend-shared/tableSearch.mjs'
import '../../frontend-shared/tableSearch.css'
import { createRequestButton, createRequestSwitch } from '../../frontend-shared/requestActions.mjs'
import '../../frontend-shared/requestButton.css'
import 'element-plus/dist/index.css'
import './taskTables.css'
import './formDialog.css'
import './desktop.css'
import axios from 'axios'
import App from './App.vue'
import { redirectToMobileSite } from './deviceRedirect'
import {
  installAuthSessionInterceptors,
  installAuthStorageListener,
} from './authSession'

installAuthSessionInterceptors(axios)
installAuthStorageListener()

if (!redirectToMobileSite()) {
  createApp(App).use(ElLoading).use(ElMessage).use(ElMessageBox)
    .provide("videoPreview", videoPreviewApi(axios, API))
    .provide("sourceVideo", sourceVideoApi(axios, API))
    .component('TableSearch', createTableSearch({ defineComponent, h }, ElInput, Search))
    .component('RequestButton', createRequestButton({ defineComponent, h, ref }, ElButton, ElMessage.error))
    .component('RequestSwitch', createRequestSwitch({ defineComponent, h, ref }, ElSwitch, ElMessage.error))
    .mount('#app')
}
