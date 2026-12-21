import os
import h5py
import re
import pandas as pd
import numpy as np
import pandana as pdna
import sqlite3
import pathlib
import inro.emme.database.emmebank as _eb

SOUNDCAST_ROOT = (
    r"\\aws-model10\Model Data 2\rtp_2026_2050\final_runs"
    r"\sc_base_year_2023_final\soundcast"
)
OUTPUT_DIR = r"C:\workspace\LWJA\results"


def assign_nodes_to_dataset(dataset, network, column_name, x_name, y_name):
    """Adds an attribute node_ids to the given dataset."""
    dataset[column_name] = network.get_node_ids(
        dataset[x_name].values, dataset[y_name].values
    )


def process_net_attribute(network, attr, fun, distances):
    # print "Processing %s" % attr
    newdf = None
    for dist_index, dist in distances.items():
        res_name = "%s_%s" % (
            re.sub("_?p$", "", attr),
            dist_index,
        )  # remove '_p' if present
        # print res_name
        res_name_list.append(res_name)
        aggr = network.aggregate(dist, type=fun, decay="flat", name=attr)
        if newdf is None:
            newdf = pd.DataFrame({res_name: aggr, "node_ids": aggr.index.values})
        else:
            newdf[res_name] = aggr
    return newdf


def get_weighted_jobs(household_data, new_column_name):
    for res_name in res_name_list:
        weighted_res_name = new_column_name + res_name
        household_data[weighted_res_name] = (
            household_data[res_name] * household_data["hh_p"]
        )
        # print weighted_res_name
    return household_data


def get_average_jobs(household_data, geo_boundry, new_columns_name):
    data = (
        household_data[
            [geo_boundry, "hh_p"]
            + res_name_list
            + ["HHweighted_" + i for i in res_name_list]
        ]
        .groupby([geo_boundry])
        .sum()
    )
    data.reset_index(inplace=True)
    for res_name in res_name_list:
        weighted_res_name = "HHweighted_" + res_name
        averaged_res_name = new_columns_name + res_name
        data[averaged_res_name] = data[weighted_res_name] / data["hh_p"]
    return data


def get_average_jobs_transit(transit_data, geo_attr, parcel_attributes_list):
    """Calculate the weighted average number of jobs available across a geography."""

    for attr in parcel_attributes_list:
        # print 'process attribute: ', attr

        # Calculated weight values
        weighted_attr = "HHweighted_" + attr
        transit_data[weighted_attr] = transit_data["hh_p"] * transit_data[attr]

    # Group results by geographic defintion
    transit_data_groupby = (
        transit_data[
            [geo_attr, "hh_p"]
            + parcel_attributes_list
            + ["HHweighted_" + i for i in parcel_attributes_list]
        ]
        .groupby([geo_attr])
        .sum()
    )
    # Make sure geography has at least 1 household so we can compute a weighted average
    transit_data_groupby["hh_p"] = transit_data_groupby["hh_p"].replace(0, 1)
    transit_data_groupby.reset_index(inplace=True)
    for attr in parcel_attributes_list:
        weighted_attr = "HHweighted_" + attr
        averaged_attr = "HHaveraged_" + attr
        transit_data_groupby[averaged_attr] = (
            transit_data_groupby[weighted_attr] / transit_data_groupby["hh_p"]
        )
    return transit_data_groupby


def get_transit_information(state, bank):
    """Extract transit travel times from skim matrices, between all zones"""

    # Bus and rail travel times are the sum of access, wait time, and in-vehicle times; Bus and rail have separate paths
    bus_time = (
        bank.matrix("auxwa").get_numpy_data()
        + bank.matrix("twtwa").get_numpy_data()
        + bank.matrix("ivtwa").get_numpy_data()
    )
    rail_time = (
        bank.matrix("auxwr").get_numpy_data()
        + bank.matrix("twtwr").get_numpy_data()
        + bank.matrix("ivtwr").get_numpy_data()
    )
    ferry_time = (
        bank.matrix("auxwf").get_numpy_data()
        + bank.matrix("twtwf").get_numpy_data()
        + bank.matrix("ivtwf").get_numpy_data()
    )
    if state.input_settings.abm_model == "daysim":
        p_ferry_time = (
            bank.matrix("auxwp").get_numpy_data()
            + bank.matrix("twtwp").get_numpy_data()
            + bank.matrix("ivtwp").get_numpy_data()
        )
    commuter_rail_time = (
        bank.matrix("auxwc").get_numpy_data()
        + bank.matrix("twtwc").get_numpy_data()
        + bank.matrix("ivtwc").get_numpy_data()
    )
    # Take the shortest transit time between bus or rail
    # transit_time = np.minimum(bus_time, rail_time)
    transit_list = [bus_time, rail_time, ferry_time, commuter_rail_time]
    if state.input_settings.abm_model == "daysim":
        transit_list.append(p_ferry_time)
    transit_time = np.minimum.reduce(
        transit_list
    )
    transit_time = transit_time[0:3700, 0:3700]
    transit_time_df = pd.DataFrame(transit_time)
    transit_time_df["from"] = transit_time_df.index
    transit_time_df = pd.melt(
        transit_time_df,
        id_vars="from",
        value_vars=list(transit_time_df.columns[0:3700]),
        var_name="to",
        value_name="travel_time",
    )

    # Join with parcel data; add 1 to get zone ID because emme matrices are indexed starting with 0
    transit_time_df["to"] = transit_time_df["to"] + 1
    transit_time_df["from"] = transit_time_df["from"] + 1

    return transit_time_df


# def process_transit_attribute(transit_time_data, time_max,  attr_list, origin_df, dest_df):

#    # Select OD pairs with travel time under time_max threshold
#    transit = transit_time_data[transit_time_data.travel_time <= time_max]
#    # Remove intrazonal transit trips; assuming access will not be via transit within zones
#    transit = transit[transit['from'] != transit['to']]

#    # Calculate total jobs at destination TAZs
#    dest_transit = transit.merge(dest_df, left_on='to', right_on='TAZ_P', how = 'left')
#    dest_transit = pd.DataFrame(dest_transit.groupby(dest_transit['from'])[attr_list].sum())
#    dest_transit.reset_index(inplace=True)

#    origin_dest = origin_df.merge(dest_transit, left_on='TAZ_P', right_on='from', how='left')
#    # groupby destination information by origin geo id
#    origin_dest_emp = pd.DataFrame(origin_dest.groupby('PARCELID')[attr_list+['HH_P']].sum())
#    origin_dest_emp.reset_index(inplace=True)

#    return origin_dest_emp


def bike_walk_jobs_access(links, nodes, parcel_df, parcel_geog, distances, geo_list):
    """Calculate weighted average numbers of jobs available to a parcel by mode, within a max distance."""

    parcel_attributes = {"sum": ["emptot_p"]}

    # assign impedance
    imp = pd.DataFrame(links.Shape_Length)
    imp = imp.rename(columns={"Shape_Length": "distance"})

    links = links[
        links["to_node_id"].isin(nodes.index) & links["from_node_id"].isin(nodes.index)
    ]

    # create pandana network
    net = pdna.network.Network(
        nodes.x, nodes.y, links.from_node_id, links.to_node_id, imp
    )

    for dist in distances:
        # print dist
        net.precompute(dist)

    # assign network nodes to parcels, for buffer variables
    assign_nodes_to_dataset(parcel_df, net, "node_ids", "xcoord_p", "ycoord_p")
    x, y = parcel_df.xcoord_p, parcel_df.ycoord_p
    parcel_df["node_ids"] = net.get_node_ids(x, y)

    # start processing attributes
    newdf = None
    for fun, attrs in parcel_attributes.items():
        for attr in attrs:
            net.set(parcel_df.node_ids, variable=parcel_df[attr], name=attr)
            res = process_net_attribute(net, attr, fun, distances)
            if newdf is None:
                newdf = res
            else:
                newdf = pd.merge(newdf, res, on="node_ids", copy=False)

    # parcel level jobs - weighted
    new_parcel_df = pd.merge(
        newdf, parcel_df[["node_ids", "hh_p"] + geo_list], on="node_ids", copy=False
    )

    # Append results to initally empty df
    df = pd.DataFrame()

    for geo in geo_list:
        # print 'processing', geo
        new_parcel_df = get_weighted_jobs(new_parcel_df, "HHweighted_")
        # flag the minority tracts
        new_parcel_df_groupby = get_average_jobs(new_parcel_df, geo, "HHaveraged_")

        _df = new_parcel_df_groupby[
            [geo] + ["HHaveraged_emptot_1", "HHaveraged_emptot_3"]
        ].copy()
        _df.columns = ["geography_value", "jobs_1_mile_walk", "jobs_3_mile_bike"]
        _df["geography_group"] = geo
        df = pd.concat([df, _df])

    # df = pd.melt(df, 'Geography', var_name='Data Item')
    # df['Grouping'] = 'Total'
    # df.rename(columns={'value':'Value'},inplace=True)

    return df


def get_parcel_data_max_travel_time(
    travel_time_df,
    max_time,
    origin_df,
    dest_df,
    parcel_attributes_list,
    include_intrazonal=True,
):
    travel_time_df = travel_time_df[travel_time_df.travel_time <= max_time]
    # Remove intrazonal transit trips; assuming access will not be via transit within zones
    if not include_intrazonal:
        travel_time_df = travel_time_df[travel_time_df["from"] != travel_time_df["to"]]
    # Calculate total jobs at destination TAZs
    reachable_destinations = travel_time_df.merge(
        dest_df, left_on="to", right_on="taz_p", how="left"
    )
    reachable_destinations = reachable_destinations.groupby(
        reachable_destinations["from"]
    )[parcel_attributes_list].sum()

    reachable_destinations.reset_index(inplace=True)

    origin_dest = origin_df.merge(
        reachable_destinations, left_on="taz_p", right_on="from", how="left"
    )

    # groupby destination information by origin geo id
    origin_dest_emp = pd.DataFrame(
        origin_dest.groupby("parcelid")[parcel_attributes_list + ["hh_p"]].sum()
    )

    origin_dest_emp.reset_index(inplace=True)
    return origin_dest_emp

    # get the origin geography level household info
    # transit_hh_emp = origin_dest_emp.merge(parcel_geog[geo_list+['ParcelID']], left_on='PARCELID', right_on='ParcelID', how='left')


def add_employment_data(parcel_df, all_jobs_file, living_wage_file):
    all_jobs_df = pd.read_csv(
        all_jobs_file, usecols=["parcel_id", "emp_covered"]
    )
    all_jobs_df = all_jobs_df.groupby("parcel_id", as_index=False)[
        "emp_covered"
    ].sum()
    all_jobs_df.rename(
        columns={"parcel_id": "parcelid", "emp_covered": "all_jobs"},
        inplace=True,
    )

    living_wage_df = pd.read_csv(
        living_wage_file, usecols=["parcel_id", "emp_covered"]
    )
    living_wage_df = living_wage_df.groupby("parcel_id", as_index=False)[
        "emp_covered"
    ].sum()
    living_wage_df.rename(
        columns={"parcel_id": "parcelid", "emp_covered": "living_wage_estimate"},
        inplace=True,
    )

    parcel_employment_df = parcel_df.drop(columns=["emptot_p"]).merge(
        all_jobs_df, on="parcelid", how="left"
    )
    parcel_employment_df = parcel_employment_df.merge(
        living_wage_df, on="parcelid", how="left"
    )
    parcel_employment_df[["all_jobs", "living_wage_estimate"]] = (
        parcel_employment_df[["all_jobs", "living_wage_estimate"]].fillna(0)
    )
    return parcel_employment_df


def calculate_jobs_accessibility(
    travel_time_df,
    max_time,
    origin_df,
    parcel_employment_df,
    parcel_geog,
    geo_list,
    employment_column,
    hh_df,
    person_df,
    person_output_path,
):
    parcel_attributes_list = [employment_column]
    dest_df = parcel_employment_df.groupby("taz_p", as_index=False)[
        parcel_attributes_list
    ].sum()
    dest_df["taz_p"] = dest_df["taz_p"].astype("object")

    origin_dest_emp = get_parcel_data_max_travel_time(
        travel_time_df,
        max_time,
        origin_df,
        dest_df,
        parcel_attributes_list,
        include_intrazonal=False,
    )
    parcel_access_df = origin_dest_emp.merge(
        parcel_geog[geo_list + ["ParcelID"]],
        left_on="parcelid",
        right_on="ParcelID",
        how="left",
    )

    df = pd.DataFrame()
    averaged_jobs_column = "HHaveraged_" + employment_column
    for geo in geo_list:
        average_jobs_df = get_average_jobs_transit(
            parcel_access_df, geo, parcel_attributes_list
        )
        _df = average_jobs_df[[geo, averaged_jobs_column]].copy()
        _df.loc[:, "geography_group"] = geo
        _df.columns = ["geography", "value", "geography_group"]
        df = pd.concat([df, _df])

    if "prace" in person_df.columns:
        person_access_df = person_df[["hhno", "pno", "prace"]].merge(
            hh_df[["hhno", "hhparcel"]], on="hhno", how="left"
        )
        person_access_df = person_access_df.merge(
            origin_dest_emp, left_on="hhparcel", right_on="parcelid", how="left"
        )
        person_access_df.to_csv(person_output_path)

        race_access_df = (
            person_access_df.groupby("prace", as_index=False)[employment_column]
            .mean()
        )
        race_access_df.rename(
            columns={"prace": "geography", employment_column: "value"},
            inplace=True,
        )
        race_access_df["geography_group"] = "race"
        df = pd.concat([df, race_access_df])

    return df


def main(state):
    output_dir = OUTPUT_DIR
    if not os.path.exists(output_dir):
        os.makedirs(output_dir)

    # Define time buffer for transit - caclulate available jobs at this travel time or less
    # time_max = 45

    geo_list = [
        "CountyName",
        "region",
        "GrowthCenterName",
        "rg_proposed",
        "Census2020Tract",
        "rgc_binary",
        "equity_focus_areas_2023__efa_dis",
        "equity_focus_areas_2023__efa_older",
        "equity_focus_areas_2023__efa_lep",
        "equity_focus_areas_2023__efa_pov200",
        "equity_focus_areas_2023__efa_poc",
        "equity_focus_areas_2023__efa_youth"
    ]

    global res_name_list
    res_name_list = []

    distances = {  # miles to feet;
        # 1: 2640, # 0.5 mile
        1: 5280,  # 1 mile
        3: 15840,  # 3 miles
    }

    parcel_df = pd.read_csv(
        os.path.join(SOUNDCAST_ROOT, "outputs", "landuse", "parcels_urbansim.txt"),
        sep="\s+",
    )
    # parcel_df['region'] = 1
    nodes = pd.read_csv(
        os.path.join(SOUNDCAST_ROOT, "inputs", "base_year", "all_streets_nodes.csv")
    )
    nodes.set_index("node_id", inplace=True)  # required for newer version of pandana
    links = pd.read_csv(
        os.path.join(SOUNDCAST_ROOT, "inputs", "base_year", "all_streets_links.csv"),
        index_col=None,
    )

    # Load geography lookups and join to parcel data
    parcel_geog = pd.read_sql_table(
        "parcel_" + state.input_settings.base_year + "_geography",
        state.conn,
    )

    parcel_geog["region"] = 1

    # Create a field that identifies whether parcel is inside or outside of an RGC
    parcel_geog["rgc_binary"] = 0
    parcel_geog.loc[parcel_geog["GrowthCenterName"] != "Not in RGC", "rgc_binary"] = 1

    parcel_df = pd.merge(
        parcel_df, parcel_geog, left_on="parcelid", right_on="ParcelID", how="left"
    )

    workspace_dir = os.path.dirname(os.path.abspath(__file__))
    parcel_employment_df = add_employment_data(
        parcel_df,
        os.path.join(workspace_dir, "all_jobs.csv"),
        os.path.join(workspace_dir, "living_wage_estimate.csv"),
    )
    parcel_employment_df.to_csv(
        os.path.join(output_dir, "parcels_with_employment.csv"), index=False
    )

    # Join race from the synthetic population
    myh5 = h5py.File(
        os.path.join(SOUNDCAST_ROOT, "inputs", "scenario", "landuse", "hh_and_persons.h5"),
        "r",
    )

    hh_df = pd.DataFrame()
    for col in myh5["Household"].keys():
        hh_df[col] = myh5["Household"][col][:]
    person_df = pd.DataFrame()
    for col in myh5["Person"].keys():
        person_df[col] = myh5["Person"][col][:]

    #######################################################
    # Access to Jobs by Walking and Biking (via all-streets network)
    #######################################################

    df = bike_walk_jobs_access(
        links, nodes, parcel_df, parcel_geog, distances, geo_list
    )
    df.to_csv(os.path.join(output_dir, "walk_bike_jobs_access.csv"))

    #######################################################
    # Access to Jobs by Transit (via TAZ-based skims)
    #######################################################

    # Work with only necessary cols
    origin_df = parcel_employment_df[["parcelid", "taz_p", "hh_p"]]

    # extract transit travel time from emme matrices from AM time period
    reverse_dict = {value: key for key, value in state.network_settings.sound_cast_net_dict.items()}
    bank = _eb.Emmebank(
        os.path.join(SOUNDCAST_ROOT, "Banks", reverse_dict["am"], "emmebank")
    )
    transit_time_df = get_transit_information(state, bank)

    # Set threshold travel time
    transit_time_max = 45
    auto_time_max = 30

    for employment_column in ["all_jobs", "living_wage_estimate"]:
        df = calculate_jobs_accessibility(
            transit_time_df,
            transit_time_max,
            origin_df,
            parcel_employment_df,
            parcel_geog,
            geo_list,
            employment_column,
            hh_df,
            person_df,
            os.path.join(
                output_dir,
                "transit_jobs_access_person_" + employment_column + ".csv",
            ),
        )
        df.to_csv(
            os.path.join(
                output_dir, "transit_jobs_access_" + employment_column + ".csv"
            )
        )

    #######################################################
    # Access to Jobs by Auto (via TAZ-based skims)
    #######################################################

    # Calculate auto time access
    auto_time = bank.matrix("sov_inc2t").get_numpy_data()

    auto_time = auto_time[0:3700, 0:3700]
    auto_time_df = pd.DataFrame(auto_time)
    auto_time_df["from"] = auto_time_df.index
    auto_time_df = pd.melt(
        auto_time_df,
        id_vars="from",
        value_vars=list(auto_time_df.columns[0:3700]),
        var_name="to",
        value_name="travel_time",
    )

    # Join with parcel data; add 1 to get zone ID because emme matrices are indexed starting with 0
    auto_time_df["to"] = auto_time_df["to"] + 1
    auto_time_df["from"] = auto_time_df["from"] + 1

    for employment_column in ["all_jobs", "living_wage_estimate"]:
        df = calculate_jobs_accessibility(
            auto_time_df,
            auto_time_max,
            origin_df,
            parcel_employment_df,
            parcel_geog,
            geo_list,
            employment_column,
            hh_df,
            person_df,
            os.path.join(
                output_dir,
                "auto_jobs_access_person_" + employment_column + ".csv",
            ),
        )
        df.to_csv(
            os.path.join(
                output_dir, "auto_jobs_access_" + employment_column + ".csv"
            )
        )


if __name__ == "__main__":
    import toml
    from pathlib import Path
    from types import SimpleNamespace
    from sqlalchemy import create_engine

    #Load input config files
    config_dir = os.path.join(SOUNDCAST_ROOT, "configuration")
    input_cfg = toml.load(os.path.join (config_dir, "input_configuration.toml"))
    network_cfg = toml.load(os.path.join(config_dir , "network_configuration.toml"))

    #Database
    DB_PATH = os.path.join(SOUNDCAST_ROOT, "inputs","db", input_cfg["db_name"])
    engine = create_engine("sqlite://", creator=lambda: sqlite3.connect(str(DB_PATH)))
    

    state = SimpleNamespace(
            input_settings = SimpleNamespace(**input_cfg),
            network_settings = SimpleNamespace(**network_cfg),
            conn = engine,
        )
    main(state)


