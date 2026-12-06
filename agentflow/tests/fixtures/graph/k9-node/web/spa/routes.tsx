import { createBrowserRouter } from "react-router-dom";
import { OrderView } from "../components/OrderView";

function Shell() {
  return <main />;
}

export const router = createBrowserRouter([
  { path: "/shop", Component: Shell, children: [{ path: "orders", Component: OrderView }] },
]);
