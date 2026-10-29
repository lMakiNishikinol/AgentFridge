import { useState } from 'react'
import { ImageOff } from 'lucide-react'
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
  return (
    <div className={styles.frame}>
      {src && failedSource !== src ? (
        <img
          src={src}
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
      {illustration && src && failedSource !== src && (
        <span className={styles.caption}>示意图</span>
      )}
    </div>
  )
}
