import { TriangleAlert } from 'lucide-react'
import { Field } from '@/shared/components/ui/Field/Field'
import { FieldDescription } from '@/shared/components/ui/FieldDescription/FieldDescription'
import { FieldError } from '@/shared/components/ui/FieldError/FieldError'
import { Input } from '@/shared/components/ui/Input/Input'
import { Label } from '@/shared/components/ui/Label/Label'
import type { ModelFieldView } from '@/features/settings/utils/modelSettingsView'
import styles from './ModelField.module.css'

interface ModelFieldProps {
  field: ModelFieldView
  value: string
  disabled: boolean
  error?: string
  onChange: (value: string) => void
}

/** 单个模型字段：受控输入 + 默认值说明 + 已自定义标记 + 后果警告。 */
export default function ModelField({ field, value, disabled, error, onChange }: ModelFieldProps) {
  const describedBy = `${field.id}-default`
  return (
    <Field data-invalid={Boolean(error)}>
      <div className={styles.labelRow}>
        <Label htmlFor={field.id}>{field.label}</Label>
        {field.overridden && (
          <span className={styles.badge} title="有效值与后端默认值不同">
            已自定义
          </span>
        )}
      </div>
      <Input
        id={field.id}
        name={field.key}
        value={value}
        disabled={disabled}
        onChange={(event) => onChange(event.target.value)}
        aria-invalid={Boolean(error)}
        aria-describedby={describedBy}
        autoComplete="off"
        spellCheck={false}
        placeholder="填写模型名称"
      />
      <FieldDescription id={describedBy} className={styles.defaultLine}>
        {field.defaultText}
      </FieldDescription>
      <p className={styles.purpose}>{field.purpose}</p>
      {error && <FieldError>{error}</FieldError>}
      {field.warning && (
        <p className={styles.warning} role="note">
          <TriangleAlert size={15} aria-hidden="true" />
          <span>{field.warning}</span>
        </p>
      )}
    </Field>
  )
}
