import { type InputHTMLAttributes, type ReactNode, useState } from "react";
import { EyeIcon, EyeOffIcon } from "./Icons";

interface IconInputProps extends Omit<InputHTMLAttributes<HTMLInputElement>, "children"> {
  icon: ReactNode;
}

export function IconInput({ icon, className, ...props }: IconInputProps) {
  return (
    <div className={`input-wrap ${className ?? ""}`}>
      <span className="input-icon" aria-hidden="true">
        {icon}
      </span>
      <input className="input-control has-icon" {...props} />
    </div>
  );
}

interface SecretInputProps extends Omit<InputHTMLAttributes<HTMLInputElement>, "type" | "children"> {
  icon: ReactNode;
  showLabel: string;
  hideLabel: string;
}

export function SecretInput({ icon, showLabel, hideLabel, disabled, className, ...props }: SecretInputProps) {
  const [visible, setVisible] = useState(false);

  return (
    <div className={`input-wrap ${className ?? ""}`}>
      <span className="input-icon" aria-hidden="true">
        {icon}
      </span>
      <input
        className="input-control has-icon has-toggle"
        type={visible ? "text" : "password"}
        disabled={disabled}
        {...props}
      />
      <button
        type="button"
        className="input-toggle"
        aria-label={visible ? hideLabel : showLabel}
        aria-pressed={visible}
        disabled={disabled}
        onClick={() => setVisible((v) => !v)}
      >
        {visible ? <EyeOffIcon size={16} /> : <EyeIcon size={16} />}
      </button>
    </div>
  );
}
