defmodule TeslaMateWeb.MapComponents do
  @moduledoc """
  Defines the tile layer of the maps once, for both its consumers: the map
  hooks, which read it from `data-tile-layer`, and the preconnect hint, which
  sets up the connection to the tile server before the hooks mount.
  """

  use Phoenix.Component

  # Amap road tiles use GCJ-02, the same coordinate system supplied by the
  # XPENG vehicle feed. Keeping both on GCJ-02 avoids a marker-to-tile offset.
  @tile_url "https://webrd0{s}.is.autonavi.com/appmaptile?lang=zh_cn&size=1&scale=1&style=8&x={x}&y={y}&z={z}"
  @tile_origin "https://webrd01.is.autonavi.com"

  @tile_layer Jason.encode!(%{
                url: @tile_url,
                options: %{
                  maxZoom: 19,
                  subdomains: ["1", "2", "3", "4"],
                  attribution: ~s(&copy; <a href="https://www.amap.com/">高德地图 AutoNavi</a>),
                  referrerPolicy: "strict-origin-when-cross-origin"
                }
              })

  @doc "The tile layer as JSON for the `data-tile-layer` attribute of a map hook."
  def tile_layer, do: @tile_layer

  @doc "Starts DNS and TLS to the tile server while the page loads."
  def tile_preconnect(assigns) do
    assigns = assign(assigns, :href, @tile_origin)

    ~H"""
    <link rel="preconnect" href={@href} />
    """
  end
end
