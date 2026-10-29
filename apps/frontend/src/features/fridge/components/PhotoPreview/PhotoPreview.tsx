import { useEffect, useRef } from 'react'
import { X } from 'lucide-react'
import styles from './PhotoPreview.module.css'

export default function PhotoPreview({
  photo,
  index,
  onRemove,
}: {
  photo: File
  index: number
  onRemove: () => void
}) {
  const image = useRef<HTMLImageElement>(null)
  useEffect(() => {
    const url = URL.createObjectURL(photo)
    if (image.current) image.current.src = url
    return () => URL.revokeObjectURL(url)
  }, [photo])
  return (
    <div className={styles.preview}>
      <img ref={image} alt={`待补充照片 ${index + 1}`} />
      <span>{photo.name}</span>
      <button type="button" aria-label={`移除照片 ${index + 1}`} onClick={onRemove}>
        <X size={13} />
      </button>
    </div>
  )
}
