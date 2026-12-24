import { useState } from 'react'
import { Eye, EyeOff } from 'lucide-react'

export default function PasswordField({
  id,
  label = 'Password',
  value,
  onChange,
  autoComplete = 'current-password',
  required = true,
  minLength,
  maxLength,
}) {
  const [visible, setVisible] = useState(false)
  const toggleLabel = visible ? 'Hide password' : 'Show password'

  return (
    <label className="password-field" htmlFor={id}>
      {label}
      <div className="password-field__control">
        <input
          id={id}
          name={id}
          type={visible ? 'text' : 'password'}
          autoComplete={autoComplete}
          required={required}
          minLength={minLength}
          maxLength={maxLength}
          value={value}
          onChange={onChange}
        />
        <button
          className="password-field__toggle"
          type="button"
          aria-label={toggleLabel}
          aria-pressed={visible}
          aria-controls={id}
          onClick={() => setVisible((current) => !current)}
        >
          {visible
            ? <EyeOff size={22} strokeWidth={2.4} color="#D6A84B" aria-hidden="true" />
            : <Eye size={22} strokeWidth={2.4} color="#D6A84B" aria-hidden="true" />}
        </button>
      </div>
    </label>
  )
}
