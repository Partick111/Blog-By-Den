/**
 * ESLint flat config（ESLint 10 / Vue 3 / TypeScript）
 *
 * - 规则基线：JS 推荐 + TS 推荐 + Vue essential（只卡正确性问题，不卡排版）
 * - 排版唯一来源是 Prettier：末尾的 eslint-config-prettier 会关闭所有与格式冲突的规则
 * - 忽略：构建产物、依赖、vendor 脚本（TinyMCE）、静态资源（音乐）
 *
 * 用法：npm run lint / npm run lint:fix
 */
import js from '@eslint/js'
import globals from 'globals'
import tseslint from 'typescript-eslint'
import pluginVue from 'eslint-plugin-vue'
import prettier from 'eslint-config-prettier'

export default [
  {
    ignores: ['dist/**', 'node_modules/**', 'public/tinymce/**', 'public/music/**']
  },
  js.configs.recommended,
  ...tseslint.configs.recommended,
  ...pluginVue.configs['flat/essential'],
  {
    languageOptions: {
      ecmaVersion: 'latest',
      sourceType: 'module',
      globals: { ...globals.browser, ...globals.node }
    }
  },
  {
    // Vue SFC 的 <script setup lang="ts"> 交给 TS 解析器；类型检查由 vue-tsc 负责
    files: ['**/*.vue'],
    languageOptions: {
      parserOptions: {
        parser: tseslint.parser,
        extraFileExtensions: ['.vue'],
        sourceType: 'module'
      }
    }
  },
  {
    // TS / Vue 中 no-undef 会与类型标识符、模板变量冲突（且 vue-tsc 已做此检查），关闭基础规则改用 TS 版本
    files: ['**/*.{ts,vue}'],
    rules: {
      'no-undef': 'off',
      'no-unused-vars': 'off',
      '@typescript-eslint/no-unused-vars': [
        'warn',
        { argsIgnorePattern: '^_', varsIgnorePattern: '^_' }
      ]
    }
  },
  {
    rules: {
      // 仅允许在 API 层 / 错误处理中使用 console.error / console.warn
      'no-console': ['warn', { allow: ['error', 'warn'] }],
      // Card 是首页通用容器组件（单词名），属 Vue 官方允许的基础组件例外
      'vue/multi-word-component-names': ['error', { ignores: ['Card'] }]
    }
  },
  prettier
]
