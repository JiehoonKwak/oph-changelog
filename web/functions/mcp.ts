export const onRequest = ({
  request,
  env,
}: {
  request: Request;
  env: { API: { fetch: (req: Request) => Promise<Response> } };
}) => env.API.fetch(request);
