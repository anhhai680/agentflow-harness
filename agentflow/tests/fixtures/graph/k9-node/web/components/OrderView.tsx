export function OrderView({ id }: { id: string }) {
  const load = () => fetch(`/orders/${id}`);
  return <section onClick={load}>Order</section>;
}
