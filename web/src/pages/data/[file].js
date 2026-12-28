import { read } from "../../data.js";
export const getStaticPaths = () =>
  ["reference.json", "fees.json"].map((file) => ({ params: { file } }));
export function GET({ params }) {
  return new Response(read("build/web/" + params.file), {
    headers: { "Content-Type": "application/json; charset=utf-8" },
  });
}
