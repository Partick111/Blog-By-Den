/**
 * TinyMCE 自托管编辑器公共配置（写文章弹窗 / 文章编辑页 / 关于页共用）。
 * 脚本与皮肤/主题/插件全部从 /tinymce（public 静态资源）加载，
 * license_key 使用 gpl，避免出现未注册域名的授权提示。
 *
 * 图片策略：粘贴 / 拖拽 / 本地选图一律经 images_upload_handler 上传到
 * /api/blogs/upload/（存 media/blogs/），正文里只保留 /media/blogs/... 根相对 URL；
 * 不使用 TinyMCE 默认的 base64 内嵌，避免正文膨胀撑大数据库。
 */
import { uploadArticleImage } from '@/api/blog'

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
    plugins: 'lists link code table image preview',
    toolbar:
      'undo redo | blocks | bold italic underline | bullist numlist | link image table | code preview',
    placeholder,
    // 根相对 URL（/media/...、/images/...）原样保存，不转成 http://域名 绝对地址，换域名不坏图
    convert_urls: false,
    // 粘贴 / 拖拽图片自动上传（默认即 true，显式声明意图），配合下面的 handler 替代 base64 内嵌
    automatic_uploads: true,
    images_upload_handler: imagesUploadHandler,
    content_style:
      'body{font-family:ui-sans-serif,system-ui,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;font-size:14px;line-height:1.8;color:#1f2d3d;margin:12px}',
    skin: 'oxide'
  }
}
