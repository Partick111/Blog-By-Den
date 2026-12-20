<script setup lang="ts">
import { computed, ref } from 'vue'
import Card from '@/components/Card.vue'
import HomeDraggableLayer from '@/components/HomeDraggableLayer.vue'
import HiCard from '@/components/cards/HiCard.vue'
import ClockCard from '@/components/cards/ClockCard.vue'
import CalendarCard from '@/components/cards/CalendarCard.vue'
import MusicCard from '@/components/cards/MusicCard.vue'
import ArticleCard from '@/components/cards/ArticleCard.vue'
import SocialButtons from '@/components/cards/SocialButtons.vue'
import ShareCard from '@/components/cards/ShareCard.vue'
import WriteButtons from '@/components/cards/WriteButtons.vue'
import BeianCard from '@/components/cards/BeianCard.vue'
import AIChatEntry from '@/components/AIChatEntry.vue'
import ArtWallModal from '@/components/ArtWallModal.vue'
import { Images } from 'lucide-vue-next'
import { DEFAULT_DESCRIPTION, usePageMeta } from '@/composables/usePageMeta'
import { useCenter } from '@/composables/useCenter'
import { useSize } from '@/composables/useSize'
import { useConfigStore } from '@/stores/config'
import { useArtStore } from '@/stores/art'
import { CARD_SPACING } from '@/consts'

/** 动态 SEO 元信息：首页标题 / 描述 / Open Graph / Twitter Card / canonical */
usePageMeta({
  title: '首页',
  description: DEFAULT_DESCRIPTION,
  image: '/images/logo.png',
  type: 'website',
  url: '/'
})

const center = useCenter()
const sizeStore = useSize()
// 布局切换（模板根 div 的 :class）：仅桌面散点布局（宽≥1024 且高≥520 且鼠标指针）用绝对坐标；
// 手机竖屏 / 横屏、平板、窄桌面窗口统一纵向卡片流（max-w-520 居中）。
// 注意：这段说明不能写成 <template> 根级注释——根级注释会让组件渲染为 Fragment 根，
// 使 App.vue 的 <Transition mode="out-in"> 离场钩子挂在 Fragment 上而不触发 afterLeave，
// 路由切换后 RouterView 永久空白（dev 编译保留注释，构建会剥离，问题只在开发时暴露）。
const config = useConfigStore()
const artStore = useArtStore()
const cs = computed(() => config.cardStyles)
const site = computed(() => config.siteContent)

const art = computed(() => cs.value.artCard)
const hi = computed(() => cs.value.hiCard)

function opt(card?: { width?: number; height?: number }) {
  return { width: card?.width ?? 0, height: card?.height ?? 0 }
}

/* art 卡坐标沿用蓝本：位于 hi 卡正上方 */
const artStyle = computed(() => ({
  x: center.x - opt(art.value).width / 2,
  y: center.y - opt(hi.value).height / 2 - opt(art.value).height - CARD_SPACING
}))

/* ---- 美术图（art-card） ---- */
/* 优先展示博主在照片墙设置的首页封面（/api/art/cover/），
   有缩略图时用缩略图（首屏更快），未设置时回退 site-content 的 currentArtImageId 内置配置；
   内置图与封面均为空时返回空串，模板渲染占位卡（点击仍可打开照片墙上传） */
const artUrl = computed(() => {
  if (artStore.coverUrl) {
    const covered = artStore.images.find(i => i.url === artStore.coverUrl)
    return covered?.thumb || artStore.coverUrl
  }
  const images = site.value.artImages ?? []
  const current = images.find(i => i.id === site.value.currentArtImageId)
  return current?.url || images[0]?.url || ''
})

/* 美术图点击：打开照片墙弹窗（上传 / 设封面 / 放大预览都在墙内） */
const artWallVisible = ref(false)

function openArt() {
  artWallVisible.value = true
}
</script>

<template>
  <div
    :class="
      sizeStore.dashboardLayout
        ? 'relative h-screen w-full overflow-hidden'
        : 'mx-auto flex w-full max-w-[520px] flex-col items-center gap-5 px-4 pt-20 pb-28'
    "
  >
    <!-- 顶部美术图卡片（hat 默认禁用，由 BlurredBubblesBackground 提供顶部氛围） -->
    <HomeDraggableLayer
      v-if="art?.enabled !== false"
      card-key="artCard"
      :x="artStyle.x"
      :y="artStyle.y"
      :width="opt(art).width"
      :height="opt(art).height"
      :order="art?.order"
    >
      <Card
        :width="opt(art).width"
        :height="opt(art).height"
        :x="artStyle.x"
        :y="artStyle.y"
        :order="art?.order"
        class="!p-1"
      >
        <img
          v-if="artUrl"
          :src="artUrl"
          alt="wall art"
          class="h-full w-full cursor-pointer rounded-[34px] object-cover"
          @click="openArt"
        />
        <!-- 无封面也无内置图时的占位：点击打开照片墙，博主可上传并设为封面 -->
        <div
          v-else
          class="text-secondary flex h-full w-full cursor-pointer flex-col items-center justify-center gap-2 rounded-[34px]"
          style="background: linear-gradient(135deg, #e8f4fa 0%, #d4e8f3 100%)"
          title="打开照片墙"
          @click="openArt"
        >
          <Images :size="28" />
          <span class="text-xs">照片墙</span>
        </div>
      </Card>
    </HomeDraggableLayer>

    <!-- 各卡片按蓝本绝对坐标排布（右侧：写文章/时钟/日历/音乐；底部：文章/社交/分享） -->
    <WriteButtons />
    <ClockCard />
    <CalendarCard />
    <HiCard />
    <MusicCard />
    <ArticleCard />
    <SocialButtons />
    <ShareCard />
    <BeianCard />

    <!-- 首页右下角固定位：原 LikeButton 点赞按钮已由 AI 聊天入口（AIChatEntry）接替（原 LikeButton.vue 组件文件未改动，仍用于详情页侧栏与关于页）。
         新入口自带 fixed right-5 bottom-5 z-50 定位 + 右侧滑出聊天面板（z-60），移动端保持 fixed 且不被卡片遮挡。 -->
    <AIChatEntry />

    <!-- 照片墙弹窗：art 卡片点击打开，瀑布流展示全部美术图 -->
    <ArtWallModal v-model:open="artWallVisible" />
  </div>
</template>
