/** "3", "3 and 5", "3, 5 and 8". */
export function listed(items: (number | string)[]): string {
  return items.length < 2 ? items.join() : `${items.slice(0, -1).join(", ")} and ${items[items.length - 1]}`;
}

/** Elements by their number, from the lowest: "element 4", "elements 4 to 9 and 12". */
export function elementsNumbered(numbers: number[]): string {
  const runs: [first: number, last: number][] = [];
  for (const number of numbers) {
    const run = runs[runs.length - 1];
    if (run?.[1] === number - 1) run[1] = number;
    else runs.push([number, number]);
  }
  const shown = runs.flatMap(([first, last]) => {
    const [from, to] = [first, last].map((number) => number.toLocaleString());
    return first === last ? [from] : last === first + 1 ? [from, to] : [`${from} to ${to}`];
  });
  return `${numbers.length === 1 ? "element" : "elements"} ${listed(shown)}`;
}
