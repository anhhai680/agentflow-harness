import { createBrowserRouter } from "react-router-dom";
import { loadOrders } from "../api/orders";

function OrdersPage() {
  loadOrders();
  return <main />;
}

export const router = createBrowserRouter([
  { path: "/orders", Component: OrdersPage },
]);
