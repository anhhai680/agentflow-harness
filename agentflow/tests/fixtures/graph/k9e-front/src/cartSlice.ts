import { createSlice } from "@reduxjs/toolkit";
interface CartLine { sku: string; qty: number }
interface CartState { lines: CartLine[] }
const initialState: CartState = { lines: [] };
export const cartSlice = createSlice({ name: "cart", initialState, reducers: {} });
