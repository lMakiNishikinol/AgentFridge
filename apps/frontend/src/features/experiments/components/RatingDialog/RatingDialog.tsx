import { useState, type FormEvent } from 'react'
import Modal from '@/shared/components/Modal/Modal'
import { Button } from '@/shared/components/ui/Button/Button'
import { Textarea } from '@/shared/components/ui/Textarea/Textarea'
import { requestErrorMessage } from '@/shared/api/apiResponse'
import {
  isTastyChoice,
  tastyChoiceLabels,
  tastyChoices,
  tastyChoiceValues,
  type RatingInput,
} from '@/features/experiments/types/experiments'
import styles from './RatingDialog.module.css'

const scores = [1, 2, 3, 4, 5] as const

/** 1-5 分 + 好吃三选；“一般”记作 tasty=null，不冒充好吃。 */
export default function RatingDialog({
  title,
  trigger,
  onClose,
  onSave,
}: {
  title: string
  trigger: HTMLElement | null
  onClose: () => void
  onSave: (input: RatingInput) => Promise<void>
}) {
  const [score, setScore] = useState(0)
  const [tasty, setTasty] = useState('')
  const [comment, setComment] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (score < 1 || score > 5) {
      setError('请选择 1-5 分')
      return
    }
    if (!isTastyChoice(tasty)) {
      setError('请选择好吃程度')
      return
    }
    if (comment.trim().length > 1000) {
      setError('备注最多 1000 字')
      return
    }
    setBusy(true)
    setError('')
    try {
      await onSave({
        score,
        tasty: tastyChoiceValues[tasty],
        comment,
      })
    } catch (cause) {
      setError(requestErrorMessage(cause))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Modal
      title={`评价这次实验 · ${title}`}
      description="评分和口感分开记录；只有“好吃”的配方能转为历史菜谱。"
      returnFocus={trigger}
      onClose={() => {
        if (!busy) onClose()
      }}
    >
      <form className={styles.form} onSubmit={submit}>
        <fieldset className={styles.group}>
          <legend>评分</legend>
          <div className={styles.options} role="group" aria-label="评分 1-5 分">
            {scores.map((value) => (
              <Button
                key={value}
                size="sm"
                variant={score === value ? 'default' : 'outline'}
                aria-pressed={score === value}
                onClick={() => setScore(value)}
              >
                {value} 分
              </Button>
            ))}
          </div>
        </fieldset>
        <fieldset className={styles.group}>
          <legend>好吃程度</legend>
          <div className={styles.options}>
            {tastyChoices.map((choice) => (
              <Button
                key={choice}
                size="sm"
                variant={tasty === choice ? 'default' : 'outline'}
                aria-pressed={tasty === choice}
                onClick={() => setTasty(choice)}
              >
                {tastyChoiceLabels[choice]}
              </Button>
            ))}
          </div>
        </fieldset>
        <label className={styles.comment}>
          备注
          <Textarea
            aria-label="评价备注"
            maxLength={1000}
            value={comment}
            onChange={(event) => setComment(event.target.value)}
          />
        </label>
        {error && (
          <p role="alert" className={styles.error}>
            {error}
          </p>
        )}
        <div className={styles.actions}>
          <Button variant="outline" disabled={busy} onClick={onClose}>
            取消
          </Button>
          <Button type="submit" disabled={busy}>
            {busy ? '保存中…' : '保存评价'}
          </Button>
        </div>
      </form>
    </Modal>
  )
}
