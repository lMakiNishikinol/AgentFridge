import { useState } from 'react'
import { ImageOff } from 'lucide-react'
import { resolveImageSrc } from './imageSrc'
import styles from './FoodImage.module.css'

export default function FoodImage({
  src,
  name,
  illustration = false,
}: {
  src: string | null
  name: string
  illustration?: boolean
}) {
  const [failedSource, setFailedSource] = useState<string | null>(null)
  // 后端的 /api/... 相对路径要补上 API 服务根；绝对地址与 data: 原样使用。
  const resolved = resolveImageSrc(src)
  const available = Boolean(resolved) && failedSource !== src
  return (
    <div className={styles.frame}>
      {available && resolved ? (
        <img
          src={resolved}
          alt={`${name}${illustration ? '示意图' : '图片'}`}
          loading="lazy"
          onError={() => setFailedSource(src)}
        />
      ) : (
        <div className={styles.fallback}>
          <ImageOff size={24} />
          <span>暂无图片</span>
        </div>
      )}
      {illustration && available && <span className={styles.caption}>示意图</span>}
    </div>
  )
}
