import { format } from "@/format";

export function render(items: string[], done: () => void) {
  items.map((item) => format(item));
  done();
}
