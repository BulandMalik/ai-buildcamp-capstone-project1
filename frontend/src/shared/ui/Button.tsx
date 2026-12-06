import type { ButtonHTMLAttributes } from "react";

type Props = ButtonHTMLAttributes<HTMLButtonElement> & { variant?: "primary" | "plain" | "danger" };

export function Button({ variant = "plain", className, type = "button", ...rest }: Props) {
  return <button type={type} className={`btn btn-${variant} ${className ?? ""}`.trim()} {...rest} />;
}
