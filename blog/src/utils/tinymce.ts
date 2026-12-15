/**
 * TinyMCE 自托管编辑器公共配置（写文章弹窗 / 文章编辑页 / 关于页共用）。
 * 脚本与皮肤/主题/插件全部从 /tinymce（public 静态资源）加载，
 * license_key 使用 gpl，避免出现未注册域名的授权提示。
 *
 * 图片策略：粘贴 / 拖拽 / 本地选图一律经 images_upload_handler 上传到
 * /api/blogs/upload/（存 media/blogs/），正文里只保留 /media/blogs/... 根相对 URL；
 * 不使用 TinyMCE 默认的 base64 内嵌，避免正文膨胀撑大数据库。
 *
 * 所见即所得：content_style 注入详情页同一份文章排版（styles/article.css，
 * 以 ?raw 原文嵌入并与阅读页共用），body 挂 .prose 类，标题前缀、代码块背景、
 * 引用块等与发布后的阅读效果一致；预览（preview 插件）也套用同一份样式。
 */
import { uploadArticleImage } from '@/api/blog'
import { preparePastedHtml } from '@/utils/html-clean'
import articleCss from '@/styles/article.css?raw'

/** TinyMCE 图片 blob 的最小子集（本文件 handler 只需这两个方法） */
interface EditorImageBlob {
  blob: () => Blob
  filename: () => string
}

/**
 * 图片上传处理器：成功返回本站 URL 插入正文；失败 reject，
 * TinyMCE 会在图片位置显示错误并保留占位。
 */
function imagesUploadHandler(
  blobInfo: EditorImageBlob,
  _progress: (percent: number) => void
): Promise<string> {
  return uploadArticleImage(blobInfo.blob(), blobInfo.filename())
}

export function makeTinyMceInit(height = 340, placeholder = '在这里写下文章正文…') {
  return {
    license_key: 'gpl',
    promotion: false,
    branding: false,
    base_url: '/tinymce',
    suffix: '.min',
    height,
    menubar: false,
    statusbar: true,
    // 根块统一为 <p>，并禁止 <div> 进入正文：编辑器载入旧草稿前与粘贴预处理时
    // 会先把 div 包裹拆平为 <p>（并将 div 上的颜色 / 字号 / 对齐等样式下传给子块），
    // 此处作为兜底防止残留 div 进入正文（状态栏出现 div > div > ...）
    forced_root_block: 'p',
    invalid_elements: 'div',
    plugins: 'lists link code table image preview fullscreen',
    toolbar:
      'undo redo | blocks fontsize | bold italic underline forecolor | bullist numlist | link image table | code preview fullscreen',
    // TinyMCE 7 默认 block 下拉不含代码块；显式补充「预格式化」(pre)，
    // 选中代码行后选它即可转为 <pre>，保存后渲染端 shiki 接管高亮
    block_formats:
      '正文=p; 标题 1=h1; 标题 2=h2; 标题 3=h3; 标题 4=h4; 预格式化=pre; 引用=blockquote',
    // 写文章弹窗宽度有限：工具栏按钮换行展示，避免颜色 / 全屏被收进「…」溢出菜单
    toolbar_mode: 'wrap',
    // 字号下拉：统一 px（与站内排版单位一致），不使用 Word 的 pt
    fontsize_formats: '12px 14px 16px 18px 20px 24px 32px',
    placeholder,
    // 根相对 URL（/media/...、/images/...）原样保存，不转成 http://域名 绝对地址，换域名不坏图
    convert_urls: false,
    // 粘贴 / 拖拽图片自动上传（默认即 true，显式声明意图），配合下面的 handler 替代 base64 内嵌
    automatic_uploads: true,
    images_upload_handler: imagesUploadHandler,
    // 粘贴预处理：温和剥离 Word 特征（mso-* / 字体 / 命名颜色），保留作者主动设置的
    // hex / rgb 颜色、px 字号、对齐与背景；同时拆平多层 div 包裹并保留下传样式。
    // Word 粘贴的代码是带 color:blue 等命名色的段落，渲染端会再做清理与夜间亮度自适应。
    paste_preprocess: (_editor: unknown, args: { content: string }) => {
      args.content = preparePastedHtml(args.content)
    },
    // 编辑区 body 挂上 .prose：让注入的文章排版样式（与详情页同一份 article.css）生效
    body_class: 'prose',
    content_style: [
      /* TinyMCE iframe 拿不到主文档的 CSS 变量，这里显式补齐（值同步自 styles/theme.css 的 @theme 白天配色） */
      ':root{--color-primary:#334f52;--color-secondary:#7b888e;--color-brand-secondary:#1fc9e7;--color-brand:#35bfab;}',
      'body{font-family:ui-sans-serif,system-ui,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;line-height:1.8;color:#1f2d3d;margin:12px;background:#fff;}',
      // article.css 的 .prose 带 overflow:hidden（阅读页容器用），编辑器 body 上需豁免，否则内容区无法滚动
      'body.prose{overflow:visible;}',
      articleCss,
      // TinyMCE skin 自带 .mce-content-body:not([dir="rtl"]) blockquote 灰色左边框（特异性 0,2,1），
      // 用同级选择器压回去，保持与阅读页一致的品牌色
      'body.mce-content-body.prose blockquote{border-left:3px solid var(--color-brand);}'
    ].join('\n'),
    skin: 'oxide'
  }
}
