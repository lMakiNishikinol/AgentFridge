import js from '@eslint/js'
import { globalIgnores } from 'eslint/config'
import reactHooks from 'eslint-plugin-react-hooks'
import reactRefresh from 'eslint-plugin-react-refresh'
import globals from 'globals'
import tseslint from 'typescript-eslint'

const restrictedNavigationImports = [
  'Link',
  'Navigate',
  'useNavigate',
  'useLinkClickHandler',
  'redirect',
  'redirectDocument',
  'replace',
]

export default tseslint.config([
  globalIgnores(['dist', 'node_modules']),
  {
    files: ['**/*.{ts,tsx}'],
    extends: [
      js.configs.recommended,
      tseslint.configs.recommended,
      reactHooks.configs.flat.recommended,
      reactRefresh.configs.vite,
    ],
    languageOptions: {
      ecmaVersion: 2022,
      globals: globals.browser,
    },
    rules: {
      'no-restricted-imports': [
        'error',
        {
          paths: ['react-router', 'react-router-dom', 'react-router/dom'].map(
            (name) => ({
              name,
              importNames: restrictedNavigationImports,
              message: '页面导航统一使用 React Router 的 NavLink。',
            }),
          ),
        },
      ],
      'no-restricted-globals': [
        'error',
        { name: 'fetch', message: 'AJAX 统一使用 http.ts 中的 Axios 实例。' },
        { name: 'XMLHttpRequest', message: '禁止直接使用原生 XMLHttpRequest。' },
        { name: 'location', message: '页面导航统一使用 NavLink。' },
        { name: 'history', message: '页面导航统一使用 NavLink。' },
      ],
      'no-restricted-properties': [
        'error',
        ...['window', 'globalThis', 'self'].flatMap((object) =>
          ['fetch', 'XMLHttpRequest', 'location', 'history'].map((property) => ({
            object,
            property,
            message: '网络请求统一使用 Axios；页面导航统一使用 NavLink。',
          })),
        ),
        { object: 'document', property: 'location', message: '页面导航统一使用 NavLink。' },
      ],
      'no-restricted-syntax': [
        'error',
        {
          selector: 'JSXOpeningElement[name.name="a"]',
          message: '导航元素统一使用 NavLink。',
        },
        {
          selector: 'JSXAttribute[name.name="style"]',
          message: '默认使用 Tailwind CSS 或 CSS Modules；必要例外须说明原因。',
        },
        {
          selector: 'JSXOpeningElement[name.name="style"]',
          message: '样式写入独立 CSS 文件。',
        },
      ],
    },
  },
  {
    // User-confirmed automatic routing: auth guards and first-message canonical URL.
    files: [
      'src/app/layouts/AuthEntryLayout/AuthEntryLayout.tsx',
      'src/app/layouts/ProtectedLayout/ProtectedLayout.tsx',
      'src/pages/chat/ChatPage/ChatPage.tsx',
    ],
    rules: {
      'no-restricted-imports': ['error', {
        paths: ['react-router', 'react-router-dom', 'react-router/dom'].map((name) => ({
          name,
          importNames: restrictedNavigationImports.filter((item) => item !== 'Navigate'),
          message: '普通导航使用 NavLink，自动跳转仅限已确认的路由容器。',
        })),
      }],
    },
  },
])
