defmodule TeslaMate.Locations.Geocoder do
  alias TeslaMate.Locations.Address

  defp amap_key, do: System.get_env("AMAP_KEY")

  defp client(:nominatim) do
    Tesla.client(
      [
        {Tesla.Middleware.BaseUrl, "https://nominatim.openstreetmap.org"},
        {Tesla.Middleware.Headers, [{"user-agent", "TeslaMate/#{TeslaMate.Version.version()}"}]},
        Tesla.Middleware.JSON,
        {Tesla.Middleware.Logger, debug: true, level: &log_level/1}
      ],
      {Tesla.Adapter.Finch, name: TeslaMate.HTTP, receive_timeout: 30_000}
    )
  end

  defp client(:amap) do
    Tesla.client(
      [
        {Tesla.Middleware.BaseUrl, "https://restapi.amap.com/v3/geocode"},
        {Tesla.Middleware.Headers, [{"user-agent", "XpengMate/#{TeslaMate.Version.version()}"}]},
        Tesla.Middleware.JSON,
        {Tesla.Middleware.Logger, debug: true, level: &log_level/1}
      ],
      {Tesla.Adapter.Finch, name: TeslaMate.HTTP, receive_timeout: 30_000}
    )
  end

  def reverse_lookup(lat, lon, lang \\ "en") do
    case amap_key() do
      nil -> nominatim_reverse_lookup(lat, lon, lang)
      key -> amap_reverse_lookup(key, lat, lon, lang)
    end
  end

  def details(addresses, lang) when is_list(addresses) do
    if amap_key() do
      {:ok, Enum.map(addresses, &amap_refresh_attrs/1)}
    else
      nominatim_details(addresses, lang)
    end
  end

  defp nominatim_reverse_lookup(lat, lon, lang) do
    opts = [
      format: :jsonv2,
      addressdetails: 1,
      extratags: 1,
      namedetails: 1,
      zoom: 19,
      lat: lat,
      lon: lon
    ]

    with {:ok, address_raw} <- nominatim_query("/reverse", lang, opts),
         {:ok, address} <- into_address(address_raw) do
      {:ok, address}
    end
  end

  defp nominatim_details(addresses, lang) do
    osm_ids =
      addresses
      |> Enum.reject(fn %Address{} = a -> a.osm_id == nil or a.osm_type in [nil, "unknown"] end)
      |> Enum.map(fn %Address{} = a ->
        "#{String.upcase(String.at(a.osm_type, 0))}#{a.osm_id}"
      end)
      |> Enum.join(",")

    params = [
      osm_ids: osm_ids,
      format: :jsonv2,
      addressdetails: 1,
      extratags: 1,
      namedetails: 1,
      zoom: 19
    ]

    with {:ok, raw_addresses} <- nominatim_query("/lookup", lang, params) do
      addresses =
        Enum.map(raw_addresses, fn attrs ->
          case into_address(attrs) do
            {:ok, address} -> address
            {:error, reason} -> throw({:invalid_address, reason})
          end
        end)

      {:ok, addresses}
    end
  catch
    {:invalid_address, reason} ->
      {:error, reason}
  end

  defp nominatim_query(url, lang, params) do
    case Tesla.get(client(:nominatim), url, query: params, headers: [{"Accept-Language", lang}]) do
      {:ok, %Tesla.Env{status: 200, body: body}} -> {:ok, body}
      {:ok, %Tesla.Env{body: %{"error" => reason}}} -> {:error, reason}
      {:ok, %Tesla.Env{} = env} -> {:error, reason: "Unexpected response", env: env}
      {:error, reason} -> {:error, reason}
    end
  end

  defp amap_reverse_lookup(key, lat, lon, _lang) do
    opts = [
      key: key,
      location: "#{to_string(lon)},#{to_string(lat)}",
      extensions: :base,
      output: :json
    ]

    case Tesla.get(client(:amap), "/regeo", query: opts) do
      {:ok, %Tesla.Env{status: 200, body: %{"status" => "1"} = body}} ->
        {:ok, into_amap_address(body, lat, lon)}

      {:ok, %Tesla.Env{body: %{"status" => _, "info" => info}}} ->
        {:error, {:amap_geocoding_failed, info}}

      {:ok, %Tesla.Env{} = env} ->
        {:error, {:amap_unexpected_response, env}}

      {:error, reason} ->
        {:error, reason}
    end
  end

  defp into_amap_address(raw, lat, lon) do
    re = raw["regeocode"] || %{}
    ac = re["addressComponent"] || %{}
    street = normalize_map(ac["streetNumber"])
    neighborhood = normalize_map(ac["neighborhood"])
    building = normalize_map(ac["building"])
    business = ac["businessAreas"] |> normalize_list() |> Enum.filter(&is_map/1)
    first_business = List.first(business) || %{}

    %{
      display_name: text(re["formatted_address"]),
      osm_id: :erlang.phash2({to_string(lat), to_string(lon)}),
      osm_type: "amap",
      latitude: lat,
      longitude: lon,
      name:
        first_text([
          text(building["name"]),
          text(neighborhood["name"]),
          text(street["street"]),
          text(first_business["businessArea"])
        ]),
      house_number: text(street["number"]),
      road: text(street["street"]),
      neighbourhood: text(neighborhood["name"]),
      city: text(ac["city"]),
      county: text(ac["district"]),
      postcode: nil,
      state: text(ac["province"]),
      state_district: text(ac["township"]),
      country: text(ac["country"]),
      raw: raw
    }
  end

  defp amap_refresh_attrs(%Address{} = address) do
    %{
      city: address.city,
      country: address.country,
      county: address.county,
      display_name: address.display_name,
      neighbourhood: address.neighbourhood,
      state: address.state,
      state_district: address.state_district
    }
  end

  # Address fields from Nominatim's address labels
  #
  # A label fills the field whose rank range holds the label's address rank,
  # the way Nominatim assigns ranks to GeocodeJSON fields (GEOCODEJSON_RANKS).
  # The ranks come from settings/address-levels.json, and from ADMIN_LABELS for
  # administrative boundaries. A label with two sources takes the rank seen in
  # real responses (city_block: boundaries of rank 24 in Paris and Jakarta),
  # otherwise the rank of the source used more often in OSM. Within a field the
  # more specific label goes first, and place and boundary labels go before
  # landuse labels, which describe how land is used rather than a locality.
  #
  # Beyond the documentation: a street area below rank 26 carries its highway
  # type as label (pedestrian: Red Square). A boundary's place value is its
  # label at the boundary's rank; for the undocumented ones the rank follows
  # the admin_level their boundaries carry in OSM: territory 4, department 6,
  # subdistrict mostly 7, township and subcounty 8, ward 9. region is left out:
  # its level varies by country, from a municipal district in Ireland to a
  # federal district in Russia.
  # Sources: https://github.com/osm-search/Nominatim (docs/api/Output.md,
  # settings/address-levels.json, src/nominatim_api/v1/)

  # street: ranks 25-27
  @road_labels ~w(road pedestrian footway path isolated_dwelling farm mountain_pass square locality)

  # district and locality: ranks 17-24
  @neighbourhood_labels ~w(neighbourhood city_block subdivision quarter suburb hamlet croft borough city_district ward) ++
                          ~w(residential farmyard industrial commercial allotments retail)

  # city: ranks 13-16
  @city_labels ~w(city town village township subcounty municipality subdistrict)

  # county: ranks 10-12
  @county_labels ~w(county district department)

  # state: ranks 5-9
  @state_labels ~w(state province territory)

  defp into_address(%{"error" => "Unable to geocode"} = raw) do
    unknown_address = %{
      display_name: "Unknown",
      osm_type: "unknown",
      osm_id: 0,
      latitude: 0.0,
      longitude: 0.0,
      raw: raw
    }

    {:ok, unknown_address}
  end

  defp into_address(%{"error" => reason}) do
    {:error, {:geocoding_failed, reason}}
  end

  defp into_address(raw) do
    address = %{
      display_name: Map.get(raw, "display_name"),
      osm_id: Map.get(raw, "osm_id"),
      osm_type: Map.get(raw, "osm_type"),
      latitude: Map.get(raw, "lat"),
      longitude: Map.get(raw, "lon"),
      name:
        Map.get(raw, "name") || get_in(raw, ["namedetails", "name"]) ||
          get_in(raw, ["namedetails", "alt_name"]),
      house_number: get_in(raw, ["address", "house_number"]),
      road: raw["address"] |> get_first(@road_labels),
      neighbourhood: raw["address"] |> get_first(@neighbourhood_labels),
      city: raw["address"] |> get_first(@city_labels),
      county: raw["address"] |> get_first(@county_labels),
      postcode: get_in(raw, ["address", "postcode"]),
      state: raw["address"] |> get_first(@state_labels),
      state_district: get_in(raw, ["address", "state_district"]),
      country: get_in(raw, ["address", "country"]),
      raw: raw
    }

    {:ok, address}
  end

  defp get_first(nil, _labels), do: nil
  defp get_first(_address, []), do: nil

  defp get_first(address, [label | labels]) do
    with nil <- Map.get(address, label), do: get_first(address, labels)
  end

  defp normalize_map(%{} = map), do: map
  defp normalize_map(_), do: %{}

  defp normalize_list([]), do: []
  defp normalize_list(list) when is_list(list), do: list
  defp normalize_list(_), do: []

  defp text(nil), do: nil
  defp text([]), do: nil
  defp text(value) when is_binary(value) do
    if String.trim(value) == "", do: nil, else: value
  end
  defp text(values) when is_list(values) do
    values |> Enum.map(&text/1) |> Enum.filter(& &1) |> List.first()
  end
  defp text(value), do: to_string(value)

  defp first_text(values) do
    values |> Enum.filter(& &1) |> List.first()
  end

  defp log_level({:ok, %Tesla.Env{} = env}) when env.status >= 400, do: :warning
  defp log_level({:ok, %Tesla.Env{}}), do: :info
  defp log_level({:error, _reason}), do: :error
end
