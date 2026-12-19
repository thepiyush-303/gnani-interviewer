import Link from "next/link";
import type { ComponentProps } from "react";

import { Button } from "@/components/ui/button";

/** A shadcn Button that navigates (renders a Next.js link instead of a <button>). */
export function LinkButton({
  href,
  ...props
}: Omit<ComponentProps<typeof Button>, "render" | "nativeButton"> & { href: string }) {
  return <Button nativeButton={false} render={<Link href={href} />} {...props} />;
}
