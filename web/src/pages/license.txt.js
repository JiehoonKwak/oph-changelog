import { read } from "../data.js";
export const GET = () => new Response(read("LICENSE"));
