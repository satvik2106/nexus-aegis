import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/utils";

const button = cva(
  "inline-flex items-center justify-center gap-2 rounded-lg font-medium transition disabled:pointer-events-none disabled:opacity-50 cursor-pointer",
  {
    variants: {
      variant: {
        primary: "bg-linear-to-r from-accent to-violet text-white hover:brightness-110",
        outline: "border border-line bg-surface hover:bg-raised",
        ghost: "hover:bg-raised text-muted hover:text-fg",
        danger: "border border-bad/40 text-bad hover:bg-bad/10",
      },
      size: { md: "h-9 px-4", sm: "h-7 px-2.5 text-xs" },
    },
    defaultVariants: { variant: "primary", size: "md" },
  },
);

type Props = React.ButtonHTMLAttributes<HTMLButtonElement> & VariantProps<typeof button>;

export function Button({ className, variant, size, type = "button", ...props }: Props) {
  return <button type={type} className={cn(button({ variant, size }), className)} {...props} />;
}
