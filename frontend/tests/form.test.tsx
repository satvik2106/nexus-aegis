import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ActionForm } from "@/components/form";
import { Field } from "@/components/ui/primitives";
import { ApiError } from "@/lib/api";

afterEach(cleanup);

describe("ActionForm", () => {
  it("submits field values and shows success", async () => {
    const submit = vi.fn(async () => {});
    render(<ActionForm submitLabel="Go" success="Saved." onSubmit={submit}><Field label="Name" name="name" defaultValue="Ada" /></ActionForm>);
    fireEvent.click(screen.getByRole("button", { name: "Go" }));
    expect((await screen.findByRole("status")).textContent).toBe("Saved.");
    expect(submit).toHaveBeenCalledWith({ name: "Ada" }, expect.anything());
  });

  it("shows server validation errors", async () => {
    render(<ActionForm submitLabel="Go" onSubmit={async () => {
      throw new ApiError(422, "validation_error", "Request validation failed", [{ field: "password", message: "Value error, too weak" }]);
    }}>{null}</ActionForm>);
    fireEvent.click(screen.getByRole("button", { name: "Go" }));
    expect((await screen.findByRole("alert")).textContent).toBe("password: too weak");
  });
});
