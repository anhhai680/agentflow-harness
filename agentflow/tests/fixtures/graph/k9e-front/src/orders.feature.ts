import { createFeature, createReducer } from "@ngrx/store";
interface OrdersState { ids: string[] }
const initialState: OrdersState = { ids: [] };
export const ordersFeature = createFeature({ name: "orders", reducer: createReducer(initialState) });
